# Wave 78G — Speed Up Slot-20 Memory Picker Traversal (Zero Guard Weakening)

## 1. Goal

Eliminate the `~423 s` (Metamorphose: 83 scrolls, 98 tile checks) / `~204 s` (Kotone Sekaiichi: 47 scrolls, 19 tile checks) / `~165 s` (Kotone Garakuta: 33 scrolls) Slot-20 memory-picker traversal bottleneck in `server/gk/agent/slot20.py` and `server/gk/agent/memory_thumbnail.py` while strictly preserving Wave 76A memory identity matching, Wave 75J anchor-derived targets, and every fail-closed `ProduceGuard` / plan-guard / selection invariant.

## 2. Commit SHA

See commit SHA in [README.md](README.md) (branch `t3/wave-78g-slot20-memory-picker-speedup`).

## 3. Root-Cause Timing Breakdown (Live Journal + Evidence Frames)

Forensic profiling of `gk-actions` journals and saved evidence frames (`20261231-213404` Metamorphose, `20261231-231434` Kotone Sekaiichi, `20270101-032652` Hakusen, `20270101-055403` Kotone Garakuta) identified five compounding bottlenecks:

| Run (UTC / Idol) | Total Memory Setup | Scrolls | Tile Taps | Primary Breakdown |
|---|---:|---:|---:|---|
| `20261231-213404` 氷渡香名江【メタモルフォーゼ】 | `422.7 s` (`449.8 s` w/ supports/challenge) | `83` | `98` | Pick #4 (`#148 アイドル宣言`, row 49 of 71): `345.6 s` (`82%`) — `13` up-scrolls (`26.0 s`) + `58` down-scrolls (`179.6 s`) + `95` tile taps (`137.9 s`) |
| `20261231-231434` 藤田ことね【世界一可愛い私】 | `203.5 s` (`377.1 s` total slot20) | `47` (mem) / `62` (all) | `19` (mem) / `39` (sup) | `47` scrolls = `135.0 s` (`65.3%`, `2.87 s`/scroll); Pick #1 `#61 輝くキミへ+` had `art=None` (11 taps, `28.8 s`); Pick #4 `#147` took `25` down-scrolls (`72.9 s`) |
| `20270101-055403` 藤田ことね【ガラクタロード】 | `164.7 s` | `33` | `4` | `33` scrolls = `110.9 s` (`65.7%`, `3.36 s`/scroll); Pick #1 `#94 届いて！+` took `28` down-scrolls (`96.3 s`) |
| `20270101-032652` 葛城リーリヤ【白線】 | `84.7 s` | `9` | `16` | Initial 4-slot scan `23.2 s`; `9` scrolls `30.0 s` (`3.34 s`/scroll); `16` tile taps `22.5 s` |

Exact per-scroll cost (`~2.9–3.4 s/scroll`) and failure modes measured on live `540×960` evidence (`scene-047.jpg`, `band = (414, 660)` = `246 px`, `tile_h = 90 px`, `row_pitch = 103 px`):

1. **`range(40)` cap truncated Pass 1 before row 49 (`345.6 s` Metamorphose catastrophe):** `_scroll_grid` dragged `0.50 * band_h` (`123 px`), moving only `118 px` median (`1.15` rows/scroll). In a 213-memory (71-row) inventory, `40` scrolls stopped at `~4,720 px` (~row 45), 4 rows short of `#148` (despite its true thumbnail score of `0.660`). Pass 2 then hit the `range(12)` scroll-to-top cap (only climbing ~14 rows to row 31, wasting `26 s`) and full-scanned every tile down to row 49 (`95` tile taps total).
2. **Full perception OCR read (`~1.2 s`) on every non-matching scroll page:** `_search_grid` called `await self.read(...)` after every scroll down even when `shortlist()` found zero matching tiles on that page (e.g., 25 of 28 scrolls in Kotone Garakuta Pick #1 and 22 of 25 scrolls in Kotone Sekaiichi Pick #4).
3. **Slow drag + blind `0.6 s` sleep (`1.75 s`/scroll) instead of DMM/x11 wheel + pixel settle (`~0.20 s`/scroll):** `Writer.drag` (`0.15 s + 0.60 s + 0.40 s`) + `0.60 s` sleep = `1.75 s` per 1-row move, even though DMM/x11 supports zero-fling `40 px/notch` mouse wheel scrolling (`docs/display.md`).
4. **Independent top-to-bottom rescans per slot:** `write_memories` / `write_supports` searched for one fixed target at a time from row 0 instead of selecting any remaining target encountered in grid order and fast-forwarding past already-cleared rows.
5. **Zukan OCR/punctuation mismatches + redundant initial-slot work:** `memory_thumbnail.reference()` missed `輝くキミへ+` (`zukan.json` has `輝くキ三へ+`), `200%スマイル+` (`200％スマイル+`), `せーのっ！` (`せーのっ!`), `虹色ドリーマー` (`虹色ドリーマ一`), and `届いて！+` (`届いて!+`); initial 4-slot inspection also flipped header page 2 on ambiguous non-target slots and ran an extra `self.read()` before `_cancel_picker`.

## 4. Key Changes (Pure Python, Zero Hardcoded Coordinates)

- **`server/gk/agent/memory_thumbnail.py`:**
  - Cached parsed `zukan.json` per `(path, mtime_ns, size)` and upgraded `reference()` to check icon existence via exact → `scene.norm` → shared `ocr_norm.match_canonical(..., exact_digits=True, preserve_plus=True)` (with base-name `+`/`＋` fallback preserved).
  - Added `shortlist_any(frame, tiles, icons)` (shared by `shortlist`) matching all remaining target icons in one crop pass with per-call resized-template caching. Thumbnails remain advisory ordering only and never authorize any pick.
- **`server/gk/agent/slot20.py`:**
  - Raised scroll bounds (`MAX_GRID_SCROLLS = 120`, `MAX_TOP_SCROLLS = 40`) so 213–360+ memory inventories never truncate Pass 1; computed anchor-derived safe non-skipping stride `_grid_scroll_metrics(band, frame, tiles)` (`max_safe_shift = band_h_px - tile_h_px - 8`, mathematically guaranteeing zero skipped rows).
  - Added self-calibrating DMM/x11 wheel scrolling in `_scroll_grid` / `_scroll_to_top` / `_fast_forward_grid`: probes the first scroll with `1` notch to calibrate `scrollSensitivity` without row-gutter aliasing (never lowering calibration from bottom-clamped multi-notch scrolls), uses `r.still(...)` settle, returns `None` / `0.0` immediately with zero undo/drag input whenever the picker grid vanishes (`not grid_tiles`) or tracking is lost (`shift is None`) so `_search_grid` invokes guarded `self.read()`, and only undoes + disables wheel + falls back to calibrated drag when `grid_tiles` confirms the picker grid is still present and `shift > max_safe_shift` (or 1-notch no-op `shift == 0`).
  - Skipped redundant `self.read()` after `_scroll_to_top` when already at top (`not moved_up`) and skipped per-scroll OCR round-trips when `thumbnails` are active and `shortlist_any` returns zero unseen candidates, while ALWAYS refreshing a fresh guarded `self.read()` before checking `tile_badges` / tapping any candidate tile (and on empty `grid_tiles` or `shift is None` so mid-scroll dialogs/danger screens are immediately caught by `ProduceGuard`).
  - Added multi-target single-pass matching + monotonic `cleared_offset` fast-forward with shared `_search_grid_with_skip` in both `write_memories` and `write_supports`: any remaining target encountered in grid order is verified and equipped immediately, subsequent slots fast-forward to `cleared_offset - backoff`, and any missed skipped pass automatically retries cleanly from offset `0` (and full-scan fallback when thumbnails miss).
  - Added explicit duplicate-target `Stop` guard, passed `target_idxs=want_idxs` during initial 4-slot memory inspection to skip page-2 flips on non-target slots, and returned `(idx, settled_page1_scene)` from `_identify_memory_with_scene` to eliminate the extra `self.read()` before `_cancel_picker`.
  - Sliced `f[y0:y1]` before `inv._white(...)` in `grid_tiles` (4× less HSV conversion per frame).

## 5. Verification Results

- **Hermetic 150-memory (50-row × 3-col) realistic pixel-grid benchmark (`test_wave78g_memory_picker_150_grid_speedup_wheel_and_drag`, 4 targets at rows 3, 15, 30, 48 in worst-case order `[#145, #92, #10, #46]`):**
  - **Old baseline (4 independent 118 px drags + `range(40)` cap triggering Pass-2 full scan):** `~118` drags, `~58–95` tile taps, `~130+` OCR reads (`~330–426 s` live).
  - **Wave 78G DMM/x11 wheel + thumbnails:** **`54` wheel calls (`0` drags), `4` tile taps, `16` OCR reads** (`−87%` OCR reads, `−93–96%` tile taps vs Pass-2 fallback, est. `~28–35 s` live — **~10–12× faster**).
  - **Wave 78G ADB drag + thumbnails:** **`74` drags, `4` tile taps, `16` OCR reads** (`−87%` OCR reads).
  - **Wave 78G ADB drag full scan (0 thumbnails):** **`74` drags, `165` tile taps** vs `~300` naive (`−45%` tile checks even with zero thumbnails).
- **Fail-closed safety invariants (`test_wave78g_fail_closed_safety_invariants`, `test_wave78g_wheel_calibration_ignores_bottom_clamped_scroll`, `test_wave78g_initial_slot_scan_skips_non_target_page2_and_extra_read`, `test_wave78g_memory_thumbnail_normalized_and_ocr_zukan_lookup`):**
  - High-sensitivity (`120 px/notch`) 1-notch auto-calibration, overshoot (`180 px/notch`) undo + drag fallback, bottom-clamped 3-notch scroll preserving `40.0 px/notch` calibration, no-op (`0 px/notch`) wheel probe + drag fallback, mid-run list reorder invalidating `cleared_offset` (automatic retry from top), same-row target pair (`#90` & `#92`), duplicate target refusal (`0` taps), missing memory clean cancel + `Stop`, header/inventory plan mismatch + post-match `plan guard:` refusal (`0` confirms), mid-scroll solid & textured (`strip.std() >= 8`) billing dialogs and `_fast_forward_grid` coarse-burst modals caught immediately by `ProduceGuard` with **zero** extra wheels and **zero** drags, initial-slot non-target 0-flip skip, and OCR-variant zukan lookup (`輝くキミへ+`, `届いて！+`, `200%スマイル+`) all verified.
- **Test & hygiene runs:**
  - `pytest -q server/tests/agent/test_slot20.py server/tests/agent/test_setup_targets.py server/tests/agent/test_memory_thumbnail.py`: **110 passed, 1 skipped**.
  - `python3 tools/check_policy_tags.py`: clean.
  - `git diff --check`: clean.

## 6. Next Steps

- Merge into `main` and confirm live Setup wall-time drops from `~3–7 min` to `< 1 min` on the next idol-switch Produce run.
