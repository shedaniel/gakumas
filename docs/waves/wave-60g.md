# Wave 60G — Recover Dropped White Secondary Dialog Button (`× タイトルへ`) on `日付変更` Modal (Run #19 W13)

## 1. Goal

Root-cause and fix the 05:00 JST Live Run #19 W13 stop on the `日付変更` (`日付が変わりました。`) daily reset modal, where full-frame remote PP-OCRv5 `Det` dropped the white secondary `× タイトルへ` pill button straddling the bottom of `dialog("日付変更")`, causing `day_reset.interruption(v)` to return `None` and the controller to stop safely.

## 2. Commit SHA

`pending` (branch `t3/recover-dialog-secondary-pill`; pure Python, zero Rust changes; restart **`gk-perception.service`** on this box — and optionally pull/restart `com.gakumas.ocr` on the Mac helper, though `gk-perception` now recovers remote drops automatically without waiting for a Mac restart)

## 3. Root Cause & Key Changes

### Exact Root Cause
- On the 05:00 JST Run #19 W13 `日付変更` modal (`/tmp/run19_agitato_w12b_scene.json`, `/tmp/run19_agitato_w12b_end.jpg`), remote `gk-ocr` (`by: "remote"`) emitted `dialog("日付変更")` (`box=[0.037, 0.7354, 0.9259, 0.1708]`), header `button(dim, "日付変更")`, and body panel `button(secondary, "日付が変わりました。")` (`box=[0.037, 0.7896, 0.9259, 0.1167]`), while PP-OCRv5 `Det` dropped the bottom-straddling white secondary `× タイトルへ` pill (`(174, 840, 192, 58)`).
- Wave 60E's `find_primary_pill_candidates` only scanned bright saturated orange primary pills (`state == "primary"`), AND its `covered_boxes` included `"dialog"` and tested raw `_overlap > 0.35`, which allowed both `dialog` and wide dialog-body `button` panels (`0.9259 * w`, overlapping bottom-straddling pills by `0.52 > 0.35`) to mask modal bottom buttons.

### Key Changes (Pure Python, DRY, Zero Hardcoded Coordinates/Names)
- **`server/gk/agent/vision.py`:**
  - Added shared `_iou()`, `_is_pill_geometry()` (`0.15..0.65 * w`, `0.03..0.09 * h`, aspect `1.8..6.0`, contour fill `>= 0.70`), and `_pill_is_covered()` (requires `_iou > 0.35` against wide/tall container panels `ew > 1.35 * pw or eh > 1.6 * ph`, `_overlap > 0.35` otherwise — preventing wide dialog-body panels from masking bottom-straddling pills while keeping 0 extra OCR calls once covered).
  - Added `find_dialog_secondary_pill_candidates(f, dialog_boxes, existing_boxes, *, limit=4)` scanning the bottom band of each detected `dialog.box` (`±0.08 * h`, pill center within `0.05 * h` of `dialog` bottom, white interior `S < 40, V > 220` separated from the dialog body by its dark rounded border/shadow, interior dark-text ratio `0.015..0.50`, `_button_fill_and_state == "secondary"`, zero hardcoded coordinates or button names).
  - Added unified `find_dropped_pill_candidates()` + `read_pill_text()` and wired them into `Recogniser.__call__` (excluding `"dialog"` from `covered_boxes`).
- **`server/gk/agent/perception.py`:**
  - Generalized `recover_primary_buttons` → `recover_dropped_buttons`, passing `dialog_boxes` and non-dialog `covered_boxes` into `vision.find_dropped_pill_candidates` + `vision.read_pill_text`, and reusing `vision._iou` (removing duplicate `_iou`).
- **`docs/architecture.md`:** Updated `button` element detection documentation.
- **Tests:** Added unit/regression tests in `server/tests/agent/test_vision_segments.py`, `server/tests/agent/test_perception.py`, and `server/tests/agent/test_day_reset.py`.

## 4. Verification Results

- **Read-only live replay (`/tmp/run19_agitato_w12b_scene.json` + `/tmp/run19_agitato_w12b_end.jpg`):**
  - Before recovery: `day_reset.interruption(v) == None`.
  - After `Perception.recover_dropped_buttons`: 1 crop OCR call `(60, 192)` recovers `button(secondary, "タイトルへ", box=(0.3222, 0.875, 0.3556, 0.0625))`; `day_reset.interruption(v)` returns it; `ProduceGuard().check_tap == "allow"`.
  - Second pass on already-covered scene: `0` extra OCR calls.
  - Local `Recogniser` on `/tmp/run19_agitato_w12b_end.jpg` and lossless `scene-064.png` / `scene-065.png`: `0` extra OCR calls when covered; simulated drop in local `Recogniser` recovers the white secondary pill in 1 crop OCR call (`day_reset.interruption` + `ProduceGuard == "allow"`).
- **Targeted pytest:** `test_vision_segments.py`, `test_perception.py`, `test_day_reset.py` — all passed.
- **Checks:** `python3 tools/check_policy_tags.py` and `git diff --check` clean.

## 5. Next Steps

- Restart `gk-perception.service` on the live box (pure Python perception change; `gk-actions.service` does not require restart because `day_reset.interruption(v)` already handles the recovered `button(secondary, "×タイトルへ")` / `"タイトルへ"` pill).
- Resume Live Run #19 through the guarded controller.
