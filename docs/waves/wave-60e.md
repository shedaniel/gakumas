# Wave 60E — Fix Perception Dropping Orange Bottom `チェンジ` Button on W3 `change_pick` (Run #19)

## 1. Goal

Root-cause and fix Live Run #19 (`20261227-182044-初-legend-葛城リーリヤ_Agitato_`) W3 `change_pick` 1-step repeated-tap stop (`Repeated plan for 「シュプレヒコール」`), where the orange bottom `チェンジ` primary button was clearly visible on screen yet dropped from `scene["elements"]` (`misses: 7`).

## 2. Commit SHA

`pending` (branch `t3/fix-orange-change-detection`; pure Python, zero Rust changes; restart **`gk-perception`** on this box — and optionally pull/restart `com.gakumas.ocr` on the Mac helper, though `gk-perception` now recovers remote drops automatically without waiting for a Mac restart)

## 3. Root Cause & Key Changes

### Exact Root Cause
- `gk-perception` grabs lossless BGR frames from X11 (`frames.py`) and sends them as lossless BMP to `Reader` (`gk-ocr` at `GK_OCR_URL=http://100.104.135.48:7002`, or local `Recogniser`).
- While lossy JPEG `/api/frame.jpg` (`/tmp/run19_agitato_w3b_end.jpg`, `/tmp/run19_agitato_end2.jpg`) introduced edge artifacts that nudged PP-OCRv5 `Det` above threshold on the white-on-orange-gradient text, on the **exact lossless live evidence frames** (`scene-000.png`, `scene-002.png`, `scene-003.png` under `/media/gakumas/data/produce/evidence/20261227-182044-初-legend-葛城リーリヤ_Agitato_/`), **both** local OpenVINO PP-OCRv5 and remote Mac ONNX Runtime `gk-ocr` returned **zero `Det` boxes** in the bottom orange pill region.
- Because `Recogniser.__call__` in `server/gk/agent/vision.py` was purely text-first (`for t in texts: find_button(f, t)`), whenever `Det` missed the white text on a bright orange-yellow gradient primary button pill, the entire primary button vanished from `scene["elements"]`.
- Cropping that uncovered pill and running OCR on the crop (`ocr_only=True`) reads `チェンジ` with `score = 1.0` on all 4 lossless evidence frames (`scene-000.png` .. `scene-003.png`) on both local OpenVINO and remote `gk-ocr` (~83 ms on dropped frames, 0 ms overhead when already detected).

### Key Changes (Pure Python, DRY, Zero Hardcoded Coordinates/Names)
- **`server/gk/agent/vision.py`:**
  - Extracted shared `_button_fill_and_state(f, box)` used by both `find_button` and primary pill recovery.
  - Added `find_primary_pill_candidates(f, existing_boxes, *, limit=4)` detecting uncovered bright saturated orange-yellow primary button pills by relative HSV geometry (`H in [5, 25], S > 120, V > 200`, `0.15*w..0.65*w`, `0.03*h..0.09*h`, aspect `1.8..6.0`, contour fill `>= 0.70`, interior white-text pixel ratio `0.015..0.50`, `_button_fill_and_state == "primary"`, `_overlap <= 0.35` against existing `button`/`text`/`icon`/`dialog`/`tile` elements — zero hardcoded coordinates, rejecting dialog headers, square tiles, solid bars, and dimmed buttons).
  - Added `read_primary_pill_text(texts)` to join pill OCR lines in reading order above `Ocr.MIN_SCORE`.
  - Wired `find_primary_pill_candidates` + `read_primary_pill_text` into `Recogniser.__call__`.
- **`server/gk/agent/perception.py`:**
  - Added `Perception.recover_primary_buttons(frame, scene)` reusing `vision.find_primary_pill_candidates` and `vision.read_primary_pill_text` for `scene["by"] == "remote"` frames via `self.reader(crop, ocr_only=True)` before `name_tiles` and `_last_frame_cache` storage (0 extra OCR calls when remote `gk-ocr` already detected the button).
- **`docs/architecture.md`:** Documented primary orange pill recovery under `button` element detection.
- **Tests:** Added unit/regression tests in `server/tests/agent/test_vision_segments.py` and `server/tests/agent/test_perception.py`.

## 4. Verification Results

- **Real frames (read-only, local `Recogniser` + remote `gk-ocr` + `Perception.recover_primary_buttons`):**
  - `scene-000.png`, `scene-002.png`, `scene-003.png` (lossless Run #19 frames where `remote_before == []`): recovered `button(primary, "チェンジ", score=1.0, box=[0.3222, 0.875, 0.3556, 0.0625])` on both local and remote paths.
  - `/tmp/run19_agitato_w3b_end.jpg`, `/tmp/run19_agitato_end2.jpg`: `button(primary, "チェンジ", score=1.0)` with zero extra OCR calls.
- **Run #19 replay (`campaign_state.restore` + `_scout_live_scene` + `ProduceGuard.check_tap`):**
  - Fresh resume (`pending_change is None`): re-selects `シュプレヒコール` (`decision == "allow"`).
  - After `card_change.remember`: plans `confirm_change` (`チェンジ`), `card_change.confirmation == True`, `ProduceGuard.check_tap == "allow"`.
- **Targeted pytest:** `test_vision_segments.py`, `test_perception.py`, `test_reader.py`, `test_ocr_cache.py`, `test_change_receipt.py` — `51 passed`.
- **Checks:** `python3 tools/check_policy_tags.py` (`81 policy IDs match`) and `git diff --check` clean.

## 5. Next Steps

- Restart `gk-perception.service` on the live box (`gk-gateway` and `gk-actions` do not run `perception.py`; `gk-ocr` on the Mac helper will also pick up the `vision.py` change on its next pull/restart, and `gk-perception` bridges it immediately in the meantime).
- Resume Live Run #19 (`20261227-182044-初-legend-葛城リーリヤ_Agitato_`).
