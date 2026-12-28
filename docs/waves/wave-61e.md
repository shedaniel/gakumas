# Wave 61E: Safe, Zero-Extra-Tap Battle Latency Speedups in `road.py`

## 1. Goal

Trim ~5–7 min per produce run from non-Think battle overhead (`settle`, `setup`/`read_piles`, `statuses` — 36.54m total across 8 battles in Run #20 with only 2.6s in `think`) via three surgical, strictly fail-closed changes in `server/gk/agent/road.py` with zero Eval impact, zero extra taps, zero Rust changes, and zero hardcoded coordinates/names.

## 2. Commit SHA

`pending` (branch `t3/wave-61e-battle-latency`, local commit only)

## 3. Key Changes

1. **`wait_ready()` mid-animation `r.scene()` churn & dead `_hud_pixels_stable()` fast-path (`~3.0–4.5m` saved):**
   - Added `HUD_PIXEL_STABLE_THRESHOLD = 1.5` (shared with `_wait_hand_still()`).
   - Calibrated `_hud_pixels_stable()` in `server/gk/agent/road.py` to accept full-ROI mean diff `< 1.5` (JPEG noise) or, when dark 3D stage background motion behind transparent ROI margins pushes full-ROI diff to `1.5 <= diff < 6.0`, to accept only when bright UI foreground pixels (`max(B,G,R) >= 200` in either frame, covering `>= 5%` of the ROI) stayed `< 1.5`. Still only invoked after `_hud_complete_for_pixel_confirm()` confirms a complete, un-lifted, non-partial HUD, and strictly rejects lifted UI, hidden SKIP, digit/card shifts, large background shifts, or dark-only ROIs.
   - Split `SKIP_BACK = 2.0` (normal plays, eliminating premature `r.scene()` churn mid-animation) and `SKIP_BACK_CHOICE = 0.8` (kept for choice-point cards, pile drinks, `SKIP`/turn-end modals, active `road_choices`, and post-popup `tapped=True` cycles via `r._wait_expect_popup` / `expect_popup`).
2. **Exact per-zone `read_piles()` Pass-1 completion (`~1.0–1.5m` saved):**
   - Added `_exact_zone_pile_read(report)` in `server/gk/agent/road.py`: when `tab_count > 0`, `observed_count == tab_count`, all 4 zones in `pile_scan.ZONES` are present in `counts`, `counts[z] == observed[z]` for every zone, and `sum(counts.values()) == tab_count`, marks `report["complete"] = True` even on `stop == "limit"` and skips the redundant Pass-2 full scroll. Strictly fail-closed on any missing zone header, zone mismatch, or tab-count mismatch.
3. **Deduplicate consecutive `turn - 1` `stage event` status-list reads (`~1.0–1.3m` saved):**
   - Updated `status_check_due()` in `server/gk/agent/road.py` to always read on `turn in ev_turns`, and to trigger `turn - 1 in ev_turns` only when `partial=True` (unmodeled gimmick) or HUD scalars (`hp`/`genki`/`score`) are unreadable/implausible; any scalar mismatch, misplay, or periodic check continues to trigger as before.

## 4. Verification / CRN Results

- Targeted pytest (`test_speed.py`, `test_road_drink_targets.py`, `test_pile_scan.py`, `test_wave16a_lift_and_settle.py`, `test_road.py`): **`271 passed`** (including positive + fail-closed negative unit tests for all 3 changes).
- `python3 tools/check_policy_tags.py`: **`81 policy IDs match the decision policy`**.
- `git diff --check`: clean (0 issues).

## 5. Next Steps

- Run Critic review and integrate into `main` alongside Waves 61A–61D, then verify wall-clock battle phase timings on the next live produce run.
