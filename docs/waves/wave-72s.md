# Wave 72S — Fix Challenge P-Item Slot Dim-Button `$20` OCR Misread

## Goal

Diagnose and fix `slot 20 setup: unexpected screen during the inventory scrape: 「光景篠澤広」 7 | ④30 | 0 | 合計④）+50 | 通常・SPレッスン上限` during Idol #3 (`篠澤広【光景】`) Challenge P-item slot 2 setup (`/tmp/speedrun_paused17.{jpg,json}`, `20261230-162738-初-legend-篠澤広_光景_.jsonl`).

## Commit SHA

`pending` (amended on branch `t3/wave-72s-slot20-challenge-scrape`)

## Root Cause

On `チャレンジPアイテム選択` (Challenge slot 2), the equipped slot 2 icon+badge (`↑20`) was OCR'd as `$20` and emitted by the perception detector as `{"kind": "button", "box": [0.4315, 0.1406, 0.1389, 0.0781], "text": "$20", "state": "dim"}` overlapping the slot's detected item tile `{"kind": "tile", "box": [0.437, 0.1458, 0.1222, 0.0667], "class": "item"}` (`IoU = 0.751`).

Wave 67E's `sanitize_challenge_badge_scene()` / `sanitize_challenge_badge_view()` in `server/gk/agent/slot20.py` only normalized `kind in ("text", "icon")`, so `$20` passed through untouched to `ProduceGuard.classify()` inside `inv.Scraper.read()` and tripped `real_money` (`price_jpy`). Additionally, `inv.Scraper.read()`'s `View`-to-raw fallback dropped `tile_class` when `self.raw.get("ts") != v.ts`.

## Key Changes

- **`server/gk/agent/slot20.py`**:
  - Added `_box_iou()` and `_item_tile_boxes_from_raw()` and extended `_challenge_badge_currency_replacement()` (shared by `sanitize_challenge_badge_scene()` and `sanitize_challenge_badge_view()`) to allow `kind == "button"` **strictly** when `state == "dim"` AND the box overlaps a detected `tile` (`class == "item"`) with `IoU >= 0.5` inside the verified dialog-free, disqualifier-free Challenge banner band and matches `_CHALLENGE_BADGE_CURRENCY_MISREAD_RE` (`$10..$50`/`¥10..¥50`).
  - Preserved `"class": e.tile_class` in `sanitize_challenge_badge_view()`'s scene dict conversion.
- **`server/gk/agent/inventory.py`**:
  - Preserved `"class": e.tile_class` in `Scraper.read()`'s `View`-to-raw fallback dict when `self.raw.get("ts") != v.ts`.
- **`server/tests/agent/test_slot20.py`**:
  - Added `test_wave72s_dim_button_item_tile_dollar20_replay_raw_view_and_writer_fallback` (saved-frame + embedded replay across raw, `View`, `inv.Scraper.read` live & stale-raw fallback, and `produce.inspect_produce_screen`).
  - Added `test_wave72s_dim_button_challenge_badge_sanitizer_strictly_fail_closed` (negatives for `primary`/`secondary`/`""` buttons, missing tile, `class="card"` tile, low-IoU tile, dialog, billing cues, and non-bonus prices `$9.99`/`¥160`/`$100`).

Pure Python, zero Rust changes, zero hardcoded pixel coordinates or idol/item names; all `20/20` preset and real-money guardrails preserved.

## Verification

- Saved-frame replay of `/tmp/speedrun_paused17_scene.json`: `ProduceGuard.classify(sanitize_challenge_badge_scene(mask_chrome(raw))).dangerous == False`, `produce.inspect_produce_screen(View.parse(raw))` -> `setup_wizard` / `challenge_item_picker` (`dangerous == False`).
- `pytest server/tests/agent/test_slot20.py -k "not test_live_hakusen_memories_resolve_to_logic_when_data_present" -q`: `81 passed, 1 deselected` (1 pre-existing live `/media/gakumas/data` drift test).
- `python3 tools/check_policy_tags.py`: passed.
- `git diff --check`: clean.

## Next Steps

- Ready for Critic review, cherry-pick/merge to `main`, and live speedrun continuation on Idols #3–#9.
