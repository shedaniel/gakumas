# Wave 63A-1 — Bit-Exact `Catalogue.match` LRU Crop Cache, Batched Coarse Matmul, `cv2.setNumThreads(2)` & Battle `ocr_only` Audit

## Goal

Cut perception and tile-naming CPU overhead per produce run with **100% bit-exact OCR & tile-match parity** while preserving every fail-closed battle guard.

## Commit SHA

`pending` (branch `t3/wave-63a1-catalogue-cache-and-ocr-only`)

## Key Changes

1. **Bit-exact `Catalogue` LRU crop cache + batched coarse matmul (`server/gk/agent/catalogue.py`, `server/gk/agent/perception.py`):**
   - Added a thread-safe bounded LRU cache (`OrderedDict`, `CACHE_SIZE = 2048`, mirroring `Ocr.cache` in `vision.py`) keyed by `(blake2b(shape + dtype + crop_bytes, digest_size=16), float(visible), float(least))` so every parameter affecting the match result is part of the key; `refresh()` clears the cache whenever `zukan.json` mtime changes.
   - Added `Catalogue.match_many()` (and routed `Catalogue.match()` through it for a single DRY code path) to deduplicate repeated crops within a frame, group uncached crops by coarse reference matrix (`coarse`, `coarse_ring`, or partial-visibility `cells` mask), and run a single batched matrix multiply (`queries @ refs.T`) per group before shared `_finish_match()` fine-template scoring and `+` upgrade badge disambiguation.
   - Updated `Perception.name_tiles()` to extract all grid and detector tile crops via shared `_tile_crop()` and resolve them in one `self.catalogue.match_many()` call.
2. **OpenCV thread oversubscription fix (`server/gk/agent/perception.py`, `server/gk/agent/ocrserver.py`):**
   - Set `cv2.setNumThreads(2)` on `gk-perception` and `gk-ocr` startup (`main()`) to prevent OpenCV thread oversubscription under concurrent CPU load.
3. **Fail-closed audit of all 11 battle `r.service.reader` call sites (`road.py`, `trained_hand.py`):**
   - Audited all 11 call sites (`road.py:1431, 1670, 1727, 1946, 4586, 4597, 4629, 4837, 5679` and `trained_hand.py:357, 410`).
   - **All 11 sites kept at `ocr_only=False` (strictly fail-closed)** because every single one parses a `View` and checks `view.dialog` directly or transitively (plus `battle_skip_button(view)` checking `v.dialog` and `e.state not in ("disabled", "dim")`, and `preview_copy()` checking `e.kind == "icon"`):
     - `road.py:1431` (`_verified_lesson_x`): `lesson_label_x()` → `battle_skip_button(view)` (`v.dialog`, `e.state`).
     - `road.py:1670`, `road.py:1727` (`_read_lesson_hud`): `_obstructed_scene(view)` (`view.dialog`) + `visible_exam_slots()` → `battle_skip_button(view)`.
     - `road.py:1946` (`read_hud`): `visible_exam_slots()` → `battle_skip_button(full_view)` + `_observed_hud()` → `_obstructed_scene(full_view)`.
     - `road.py:4586`, `road.py:4597` (`_confirm_lift`): `selected_label()` (`view.dialog`).
     - `road.py:4629` (`_deselect_lift`): `battle_skip_button(v)` + explicit `not v.dialog`.
     - `road.py:4837` (`_checked_selection`): explicit `if view.dialog or is_turn_end_modal(view)`.
     - `road.py:5679` (`observe_late_hud`): explicit `if scene.dialog` + `pile_scan.card_panel(scene)`.
     - `trained_hand.py:357` (`read_preview`): `clipped_duration()` (`view.dialog`) + `preview_copy()` (`view.dialog`, `battle_skip_button(view)`, `e.kind == "icon"`).
     - `trained_hand.py:410` (`current_slots`): explicit `if view.dialog` + `visible_exam_slots()` → `battle_skip_button(view)`.
4. **Unit tests (`server/tests/agent/test_catalogue_cache.py`):**
   - Added tests covering bit-exact parity across normal, `+`-upgraded, dimmed-middle, partial-visibility, tiny, duplicate, and threshold-varying crops; cache-hit skip verification; LRU eviction preserving in-batch hits; `refresh()` cache invalidation; `Perception.name_tiles()` batching; and `cv2.setNumThreads(2)` startup calls.

## Verification / Parity Benchmark Results

- **Bit-exact parity benchmark** against uncached/unbatched reference (`1462` live P図鑑 entries, real `Detector` + `find_tiles`):
  - `/tmp/run21_agitato_w18c_end.jpg`: `21/21` named crops — `ref=544.72ms` → `cold_batch=302.63ms` (`1.80×` faster) → `warm_cache=1.81ms` (**`301×` faster**, `0` misses), **0 mismatches**.
  - `/tmp/run21_agitato_w18final_end.jpg`, `/tmp/run22_agitato_end.jpg`, `/tmp/run22_agitato_complete.jpg`: `0` tile crops, **0 mismatches**.
  - Broad sweep across 12 additional `/tmp/run21_*.jpg` frames (`98` crops) + `24`-icon zukan batch (`ref=498.42ms` → `cold_batch=333.48ms` → `warm_cache=6.58ms`, `1.49×` cold / `75.7×` warm): **143 total crops, 0 mismatches (100% bit-exact)**.
- **Targeted pytest:** `test_catalogue_cache.py`, `test_perception.py`, `test_reader.py`, `test_ocr_cache.py`, `test_vision_segments.py`, `test_road.py`, `test_road_drink_targets.py`, `test_battle_targets.py` → **`293 passed in 25.67s`**.
- **Policy tags & diff hygiene:** `python3 tools/check_policy_tags.py` → `81 policy IDs match the decision policy`; `git diff --check` clean.

## Next Steps

- Integrate with Wave 63A-2 (`gk-perception` detector/watch optimizations) and run full Critic review before pushing to `origin/main`.
