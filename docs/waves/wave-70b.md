# Wave 70B — Extend `rental_picker` Refresh Budget & Overlapping Scroll Stride (Run #28)

## Goal
Diagnose and fix Live Run #28 (`20261229-181105-初-legend-氷渡香名江_メタモルフォーゼ_`, steps 1–45) stopping on `rental_picker` with `stop_rental_target_not_found` (`required rental_support s_card-3-0093 (長旅おつかれさま！) not found after 3 refreshes`). Pure Python only (zero Rust changes, zero hardcoded pixel coordinates or card/friend names, strictly fail-closed).

## Commit SHA
`pending` (branch `t3/wave-70b-rental-picker-search`)

## Root Cause
Inspected Run #28's run log (`20261229-181105-初-legend-氷渡香名江_メタモルフォーゼ_.jsonl` / `.json`, steps 1–45), saved pause frame (`/tmp/run28_meta_paused2.jpg`, `_scene.json`), and evidence trace (`/media/gakumas/data/produce/evidence/20261229-181105-初-legend-氷渡香名江_メタモルフォーゼ_/events.jsonl`, `scene-032.jpg`–`scene-074.jpg`):
1. **Guest-pool RNG exhaustion under `RENTAL_PICKER_MAX_REFRESHES = 3`:** `プラン適正` was already active (`[✔] プラン適正`), `Lv` descending sort was active, and all 3 `リスト更新` taps (`[0.5518, 0.8375]`, steps 15/26/35, spaced `17–26s` apart) cleanly hit the circular-arrows button and loaded distinct friend/guest lists (Pass 0: 8 scrolls; Pass 1: 10 scrolls; Pass 2: 8 scrolls; Pass 3: 9 scrolls to bottom `番組` Lv 40). `s_card-3-0093` (`長旅おつかれさま！`, reward `夢を叶えるために`) did not appear in those 4 draws (initial + 3 refreshes), so `setup_rental_allow_fallback=False` strictly stopped at step 45.
2. **Per-scroll blind spot from `0.56 * band_h` drag + ScrollRect inertia:** `_rental_list_swipe()` dragged `0.78 -> 0.22` (`0.56 * band_h ≈ 0.196` screen height), which with Unity ScrollRect drag momentum scrolled ~2.1–2.3 rows per swipe — jumping bottom-row cards whose reward tiles were blurred behind the frosted-glass toolbar (`holo` in `scene-065.jpg`, `ゴーヤでち` in `scene-043.jpg`) directly into the clipped top edge (`y ≈ 0.44` in `scene-066.jpg` / `scene-044.jpg`, excluded by `not r.has_plv and r.y_min < 0.45`) with zero overlapping unblurred frame.

## Key Changes
- **`server/gk/agent/produce.py`**:
  - Raised `RENTAL_PICKER_MAX_REFRESHES` from `3` to `8` (9 total friend/guest draws per visit; `setup_rental_allow_fallback=False` remains strictly fail-closed and never falls back to a wrong rental card).
  - Tightened `_rental_list_swipe()` drag span from `0.22`/`0.78` (`0.56 * band_h`) to `0.28`/`0.72` (`0.44 * band_h`) for overlapping viewports with zero per-scroll blind spots, and raised `RENTAL_PICKER_MAX_SCROLLS` from `10` to `14` so a full friend list still reaches the bottom comfortably.
- **`server/tests/agent/test_rental_picker.py`**:
  - Updated `test_rental_picker_bounded_refresh_finds_target_and_fails_closed_after_three_refreshes` to drive against `produce.RENTAL_PICKER_MAX_REFRESHES` dynamically.
  - Added `test_wave70b_rental_picker_overlapping_stride_and_extended_refresh_cap` covering the `8`-refresh / `14`-scroll bounds, tighter `0.44 * band_h` stride, strict fail-closed stop at `refreshes == 8`, and direct replay of `/tmp/run28_meta_paused2_scene.json` issuing guard-allowed `refresh_rental_picker` (`refresh=4`) at `refreshes=3`.

## Verification
- `server/tests/agent/test_rental_picker.py`: `23 passed`.
- `server/tests/agent/test_produce.py -k rental`: passed.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps
- Resume live Run #28 through the guarded controller and run independent Critic review before pushing to `origin/main`.
