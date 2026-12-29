# Wave 66A-1: Cut Battle Active Time (`-8 to -12m` / Produce, Pure Python)

## 1. Goal

Cut Battle active time by `-8 to -12m` per produce (from Run #24's `39.1m` total / `29.0m` single-attempt) with zero Eval/accuracy regression, pure Python only (`server/gk/agent/road.py` + `server/gk/agent/exam_observation.py`), zero Rust changes, and strictly fail-closed guards.

## 2. Commit SHA

`pending` (branch `t3/wave-66a1-battle-latency-speedup`, local commit only)

## 3. Key Changes

1. **Swap `read_hud` fallback order (`server/gk/agent/road.py`):**
   - When `isolated_labels` fails on crowded 4–5 card hands, try `_read_hand_slots(r, f, regions["hand"], names)` (`~0.25s`, adding its elapsed time to `roi_ms`) *before* falling back to full-frame `r.service.reader(f)` (`1.32s/call`), keeping strict exact-slot resolution fail-closed.
2. **Calibrate & fix `_hud_pixels_stable` and `exam_pixel_confirmable` (`server/gk/agent/road.py`, `server/gk/agent/exam_observation.py`):**
   - Added DRY `exam_observation.exam_pixel_confirmable(hud)` (reused by `repeated_exam(before, after)`) so verified exact-slot exam hands with `turns_left`, `hp`, and `score` can pixel-confirm without blocking on missing/None rival scores, while keeping `repeated_exam` full rival/mult/type/genki parity intact for post-status corroboration.
   - Restricted `_hud_pixels_stable` (`_hud_pixels_reject_reason` + `_core_roi_calm`) to core decision ROIs only (`hand`, `turn`, `hp`, `score`/`meter`, with `skip` verified by `_skip_visible`), never checking animated 3D stage-background ROIs (`rival0..3`, `mult`, `leading`, `genki_alt`).
   - Calibrated against Run #24 saved exam evidence (`20261228-231900-初-legend-葛城リーリヤ_Agitato_`): checks opaque top-half `card_slots` strips for `hand` and pure-white glyph core IoU/diff for `hp` / `turn` / `score` when 3D stage motion pushes full-ROI mean diff above `threshold`, achieving **`41/46` (`89.1%`)** pass rate on settled same-state pairs (up from **`0/119` (`0.0%`)** in Run #24) with **`0/20` (`0.0%`)** false-accepts on real state changes.
   - Logged every pixel-confirm rejection reason (`pixel_skip_incomplete`, `pixel_rej_<reason>`) into `exam settle` `checks` counters.
3. **Speed up `read_piles` (`server/gk/agent/road.py`):**
   - Bumped DW-Proton Pass-1 scroll notches `12 → 18` with shared DRY `_pages_have_scroll_gap(pages)` overlap guard (fails closed and retries Pass 2 at `notches=6` if a scroll gap occurs without exact per-zone count parity).
   - Added `stop_when` callback to `read_popup_texts` and wired `_exact_zone_pile_read` early-stop so `read_piles` stops as soon as `observed_count == tab_count` and all 4 zone counts match without waiting for a redundant `repeat` footer page.
   - Reused the already-located `閉じる` button and replaced post-tap `r.scene(timeout=10)` close polling with local frame check (`_skip_visible` and `not find_round_x`), falling back cleanly to `r.scene()` if still open.
4. **Final-turn `expect_end=True` fast-path (`server/gk/agent/road.py`):**
   - Added `_play_expects_battle_end(pre_state, post_state, turns_left, total, has_partial=...)` and `expect_end: bool = False` on `wait_ready`/`_wait_ready`.
   - When the mirror knows a final-turn play ends the battle (`turns_left == 1`, `plays_left <= 1`, `turn_over`, `max_turns <= total`, `not has_partial`), uses `SKIP_BACK_CHOICE` (`0.8s`) and checks `battle_over(v)` directly without looping `read_hud` OCR; immediately flips `expect_end = False` and falls back to normal `read_hud` settle if SKIP reappears on an unexpected extra turn.
5. **Speed up `read_statuses` & `corroborate_statuses` (`server/gk/agent/road.py`):**
   - Bumped DW-Proton status-popup scroll notches `6 → 12` with `_pages_have_scroll_gap` overlap retry at `notches=6`.
   - Skipped the 8-crop `corroborate_statuses` `ocr_regions` pass whenever no corroboratable status has a 2+ digit duration.

## 4. Verification / CRN Results

- Run #24 saved exam evidence replay (`20261228-231900`, 74 consecutive exam pairs): `_hud_pixels_stable` pass rate **`0/119 (0.0%) → 41/46 (89.1%)`** on settled same-state pairs, **`0/20 (0.0%)`** false-accepts on real state-change pairs.
- Targeted pytest (`test_road_battle_latency.py`, `test_exam_settle.py`, `test_speed.py`, `test_pile_scan.py`): **`66 passed`** (including 5 new Wave 66A-1 unit test suites covering all 5 items and fail-closed invariants).
- `python3 tools/check_policy_tags.py`: **`81 policy IDs match the decision policy`**.
- `git diff --check`: clean (0 issues).
- Pure Python only — zero Rust modifications, zero hardcoded coordinates/names.

## 5. Next Steps

- Run independent Critic review and integrate into `main`, then verify live Battle active-time reduction on the next Produce run.
