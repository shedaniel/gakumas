# Wave 67R — Recover downward stat correction on merged W17 `week_schedule` HUD (Run #27 W17)

## 1. Goal

Fix Live Run #27 (`20261229-115118-初-legend-氷渡香名江_メタモルフォーゼ_`, W17 `week_schedule`, steps 169–171) pausing with `wait_visit: incomplete final visit evidence` in pure Python (zero Rust changes, zero hardcoded names/coordinates), while keeping all fail-closed guards intact.

## 2. Commit SHA

`pending` (branch `t3/wave-67r-simplified-kanji-tokubetsu`, unpushed)

## 3. Root Cause

Inspecting `/tmp/run27_meta_paused3_scene.json`, `/tmp/run27_meta_paused3.jpg`, and the saved Run #27 JSON/JSONL revealed:

- Simplified-kanji `特别指導` (`别` U+522B → `別` U+5225) was **already** normalized by `server/gk/agent/scene.py::OCR_FIXES` and `crates/gk-produce-ui::ocr_norm`, so `parse_week_status()` already parsed all three options (`rest` `休む`, `consult` `相談`, `special_guidance` `特别指導`).
- The actual blocker was the W17 stat row:
  1. On W16 step 148, `state.stats["da"]` had a stale single-frame upward OCR misread (`1238` vs true `1236`).
  2. On W17 steps 169–171, full-frame PP-OCR merged all three stat values into a single wide digit box `"138012362066"`, so `parse_week_status(v).stats` returned `{'vo': None, 'da': None, 'vi': None}`.
  3. `growth.missing_map_stats()` ran 6 independent multi-scale/mask crops per column and got **6/6 unanimous** `Vo=1380`, **6/6 unanimous** `Da=1236`, and **6/6 unanimous** `Vi=2066`.
  4. Because `cur = state.stats["da"] = 1238 > 1236` (`monotonic = True`) and `parsed_val = parsed.stats.get("da") = None` (due to the merged box), the downward-correction branch in `growth.missing_map_stats()` required `parsed_val is not None` and dropped `da`, returning only `{'vo': 1380, 'vi': 2066}`.
  5. `apply_map_stats()` dropped `"138012362066"` and injected `1380` and `2066`, leaving `ws.stats["da"] = None`, so `corroborated_stats(v, st, ws)` returned `False` and `final_visit.decide()` held with `"incomplete final visit evidence"`.

## 4. Key Changes

- **`server/gk/agent/growth.py`**:
  - Extracted shared DRY `_stat_row_anchors(view)` and `_is_merged_stat_box(el, ...)` (reused by both `missing_map_stats()` and `apply_map_stats()`).
  - Extracted strictly fail-closed `_corroborated_lower_stat(view, *, rate, top_y, cap, cur, parsed_val, values)`: extends downward stale-stat correction to handle `parsed_val is None` only when there is a unique wide merged stat-row digit box overlapping the column whose text contains the `>=3`-crop `>50%` majority reading `cand` and does NOT contain stale `cur`, with `len(str(cand)) >= max(2, len(str(cur)) - 1)`, `0 < cand < cur`, non-prefix/non-suffix of `cur`, and `cur not in values`.
- **`server/tests/agent/test_produce.py`**:
  - Added `test_wave67r_run27_w17_merged_stats_and_simplified_tokubetsu_replay`: verifies `parse_week_status()` normalizes `特别指導` (U+522B → `特別指導`), recovers `Vo 1380 / Da 1236 / Vi 2066` over stale `Da 1238`, runs W17 evaluation, and plans an allowed tap (`ProduceGuard.check_tap == "allow"`).
  - Added `test_wave67r_merged_lower_stat_correction_negative_fail_closed`: 7 negative fail-closed checks (uncorroborated crop value, stale `cur` present in merged box, suffix truncation, short 2-digit substring, `<3` agreeing crops, stale `cur` in crops, multiple ambiguous merged boxes).

## 5. Verification

- **Isolated `tmp_path` Run #27 `campaign_state.restore` replay (`/tmp/run27_meta_paused3_scene.json` + `/tmp/run27_meta_paused3.jpg` with real `Reader()` and real Rust 64-deal `final_visit` forecast, `GK_W17_FORECAST=1`)**:
  - Restored stale `stats={'vo': 1380, 'da': 1238, 'vi': 2066}` (`500P`, `28/30` HP).
  - Recovered `parsed.stats={'vo': 1380, 'da': 1236, 'vi': 2066}` and updated `state.stats` to `{'vo': 1380, 'da': 1236, 'vi': 2066}`.
  - Parsed `('rest', '休む')`, `('consult', '相談')`, `('special_guidance', '特别指導')`.
  - Planned `special_guidance` (`特别指導 @ [0.6111, 0.8427]`, paired final evaluation lead `+756.6 ± 174.0 SE`, `64` deals) with `ProduceGuard.check_tap == "allow"`.
- **Targeted pytest**:
  - `server/tests/agent/test_growth_handoff.py`: `12 passed`
  - `server/tests/agent/test_produce.py -k "wave67r or wave67l"`: `5 passed, 338 deselected`
- **Checks**:
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
  - `git diff --check`: clean
  - Rust modified: `No`

## 6. Next Steps

- Run Critic review, integrate to `main`, restart `gk-actions.service`, and resume Live Run #27 from W17 `week_schedule`.
