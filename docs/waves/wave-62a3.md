# Wave 62A-3: Cut `road.py` Battle Active Time (`~8.5–10.0m` / 7-Battle Produce)

## 1. Goal

Cut `road.py` Battle active time by `~8.5–10.0m` per clean 7-battle produce (from `25.4m` in Run #21: `Setup 4.76m`, `Turns 15.90m` with `settle 9.53m`, `Post-Tail 4.76m`) with zero extra taps, strictly fail-closed guards, zero mirror drift, and pure Python changes (no Rust modifications).

## 2. Commit SHA

`pending` (branch `t3/wave-62a3-battle-speedup`, local commit only)

## 3. Key Changes

1. **Shared ROI/diff helper & `_wait_ready` Pre-OCR Hand-Still + Pixel Corroboration (`server/gk/agent/road.py`):**
   - Extracted shared `_frame_roi_diff(prev, cur, roi=None)` (DRY across `_wait_hand_still`, `_hud_pixels_stable`, and `_wait_frame_stable`).
   - Always run `_wait_hand_still` before firing the first `read_hud` in `_wait_ready` (including when `_skip_local_trusted is False`, and after popup `tapped` / `battle_skip_button(v)` transitions), and bumped `_wait_hand_still` default `limit: 0.35 → 0.75s` (keeping `hold=0.10s` so still hands return immediately while draw slides finish before OCR).
   - Tightened post-OCR pixel-corroboration nap to `max(0.05, 0.15 - ocr_elapsed)` while preserving Wave 61E's calibrated `HUD_PIXEL_STABLE_THRESHOLD = 1.5` (accepting sub-0.3 unchanged frames and live JPEG noise while strictly rejecting shifted digits/cards, lifted UI, hidden SKIP, or unavailable `r.frame()`).
2. **Turn-1 Verified `battle_spec` Fast Battle Setup (`server/gk/agent/road.py`):**
   - Added strictly fail-closed `_is_fresh_turn1_hud`, `_fast_schedule_from_spec`, and `_spec_verified_items`.
   - On fresh Turn-1 Legend exams (`not is_resumed`, `score == 0`, `turns_left == turns`, unambiguous `alternate_exam`, explicit `turn_types`/`mults`/`gimmicks`, and Turn-1 HUD `type` + `mult` agreement), skips the `14.5s` `read_schedule` modal tap/scroll; falls back to full `read_schedule` on any mismatch, missing field, or resume.
   - On fresh Turn-1 produce battles with explicitly opted-in `battle_spec["items_verified"] is True` and complete, verifiable `battle_spec` P-items, passes `skip_items=True` and `expected_item_count=len(verified_spec_items)` to `read_piles` to skip the `Pアイテム` tab tap/scroll (preserving `merge_spec_items`, `complete_items`, Challenge item handling, and `split_map_items`). Callers that omit `items_verified` (such as partial `known_items`) never skip the tab, and if an on-screen `Pアイテム(N)` badge count disagrees with `expected_item_count`, `read_piles` fails closed and scans the `Pアイテム` tab. Also bumps desktop `read_piles` Pass-1 wheel `notches: 8 → 12` (with automatic Pass-2 retry at `notches=6` if zone counts do not match).
3. **Battle Post-Tail Frame-Gate (`server/gk/agent/road.py`):**
   - Added `_wait_frame_stable(r, limit=..., poll=0.2, threshold=0.4, consecutive=2)` and gated `settled_lesson_result` and `settled_result` before firing `r.scene()` OCR, preserving exact double-read `pt_rows` verification and falling straight through on mock runners without `frame()`.

## 4. Verification / CRN Results

- New unit test suite `server/tests/agent/test_road_battle_latency.py`: **`8 passed`** (pre-OCR hand-still + pixel corroboration + strict `threshold=0.3`, `_fast_schedule_from_spec` + `_spec_verified_items` positive & fail-closed cases, desktop `read_piles` `notches=12` + `skip_items=True`/`False`, end-to-end `play_battle` Turn-1 fast setup + resume/mismatch fallbacks, and `settled_lesson_result` / `settled_result` frame-gate + no-`frame()` fallback).
- Targeted regression suite (`test_road_drink_targets.py`, `test_battle_targets.py`, `test_speed.py`, `test_pile_scan.py`, `test_exam_settle.py`, `test_road.py`, `test_road_resume.py`): **`326 passed`** across runs (with `GK_DATA=/media/gakumas/data` and `GK_PY_SO`).
- `python3 tools/check_policy_tags.py`: **`81 policy IDs match the decision policy`**.
- `git diff --check`: clean (0 issues).

## 5. Next Steps

- Run Critic review and integrate into `main`, then verify wall-clock battle phase timings (`Setup`, `settle`, `Post-Tail`) on the next live produce run.
