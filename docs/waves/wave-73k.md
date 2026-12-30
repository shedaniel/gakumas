# Wave 73K — Fix lesson `hp` fallback when OCR appends background noise

## Goal

Fix the Speedrun Idol #5 (`十王星南【赤裸々】`, W16 `Vo.レッスン` Turn 5, right after playing `私を超えて（翔）`) pause:
`Failed: battle observation unresolved without further input: incomplete or selected hand` (with `hp: None` while `turns_left: 4, genki: 23, score: 85, exact_slots: True`).

## Commit SHA

Pending (committed on branch `t3/wave-73k-lesson-hp-ocr`).

## Root Cause

On the live lossless frame (`/media/gakumas/data/logs/road-wait.png`), the single-digit white stamina `8` occupies only the left ~15 px of the 37 px `lesson_boxes()["hp"]` ROI `(438, 128, 37, 27)`, leaving patterned beige wallpaper dots and the dark diagonal piano edge across the right half of the crop. PaddleOCR consistently appended a hallucinated trailing Kanji (`'8器'`) in both packed `ocr_regions()` and isolated `_ocr_single_region()` (whereas JPEG-recompressed `/tmp/speedrun_paused36.jpg` and `hud-149.jpg` smoothed out the wallpaper dots and read `'8'`).

Because `_lesson_scalar([{'text': '8器'}])` returned `None` and lesson `hp` had no white-outlined glyph template fallback (unlike `lesson_turn` and `lesson_meter`), `hp` stayed `None` across every poll until `_wait_ready()` timed out.

## Key Changes

- **`server/gk/agent/lesson_hud.py`**:
  - Extracted shared `_region_crop(frame, regions, key)` and `_match_mask_digits(mask, max_digits=...)` helpers so `lesson_meter()` and `lesson_hp()` share one interior connected-component height/area filter and strict `_match_digit()` score+margin gate with zero DRY duplication.
  - Added strictly fail-closed `lesson_hp(frame, regions, ocr)`: no-op when `ocr is not None`; otherwise extracts 1–2 interior white-outlined digits (`V > 225, S < 45`, height `>= max(8, round(0.45 * ch))`) from `regions["hp"]` and matches each against `cards.DIGITS`.
- **`server/gk/agent/road.py`**:
  - Wired `lesson_hp(f, regions, scalar("hp"))` in `_read_lesson_hud()` before the isolated `_ocr_single_region()` fallback, keeping `selected` (`hp=None`) and `_has_alnum` fail-closed guards intact.
- **`server/tests/agent/test_lesson_hud.py`**:
  - Added `test_wave73k_lesson_hp_recovers_white_digits_and_fails_closed` (unit + 7 negative fail-closed cases),
  - Added `test_wave73k_read_hud_recovers_hp_when_ocr_appends_background_noise` (`'8器'` recovery without `reader`, plus `selected` and malformed-OCR negative guards),
  - Added `test_wave73k_saved_w16_lesson_hp_noise_replay` (`tmp_path`-isolated replay of archived `hud-149.jpg` with injected `'8器'` OCR noise).

## Verification

- Live lossless paused frame `/media/gakumas/data/logs/road-wait.png`: `lesson_hp(None) -> 8` (score `0.805`, margin `0.295`), `read_hud() -> {'turns_left': 4, 'hp': 8, 'genki': 23, 'score': 85, 'exact_slots': True}`.
- Saved `/tmp/speedrun_paused36.jpg`: `lesson_hp(None) -> 8`, `read_hud() -> {'turns_left': 4, 'hp': 8, 'genki': 23, 'score': 85, 'exact_slots': True}`.
- `pytest server/tests/agent/test_lesson_hud.py server/tests/agent/test_late_hud.py -q`
- `python3 tools/check_policy_tags.py`
- `git diff --check`

## Next Steps

- Resume Speedrun Idol #5 (`十王星南【赤裸々】`) W16 `Vo.レッスン` Turn 5 via the guarded controller.
