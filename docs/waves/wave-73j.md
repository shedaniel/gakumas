# Wave 73J — Fix lesson `genki` crop clipping on short stamina bars

## Goal

Fix the Speedrun Idol #5 (`十王星南【赤裸々】`, W14 `Viレッスン` Turn 5) pause:
`Failed: battle observation unresolved without further input: hand not stable` (preceded by `saved unverified preview 十王星南【赤裸々】-produce-lesson-1798663003.lift-1798663104447786358`).

## Commit SHA

Pending (committed on branch `t3/wave-73j-lesson-hand-unstable`).

## Root Cause

In `server/gk/agent/lesson_hud.py`, `lesson_boxes()` placed the cyan `元気` shield OCR ROI at `genki_x = round(x + 2.24*d)` (`w = min(width - genki_x, round(.40*d))`), which starts at `x = 484` on a 540×960 frame. Because the stamina bar width scales with `max_stamina`, on low-max-stamina idols (`max_stamina = 31` here) the right end of the bar — and therefore the cyan `元気` shield — shifts left (`x ≈ 476..512`). When `元気` reached two digits (`89`, digits spanning `x = 479..510`), `genki_x = 484` sliced through the middle of the leading `8`, causing OCR to flicker between `None` and `9`:

1. At T5 play 3 (`05:38:22`), `read_hud()` read `genki = None`. When the initial lift tap on `アイコンタクトの基本+` was swallowed (no card lifted, confirmed by the saved lift preview `.jpg`), both `unchanged_unselected_hand()` and `settled_preview_decision()` refused retry/recovery because `hud["genki"] is None`, raising `CardReadMismatch`.
2. In `reconsider_exam_lift()` → `observe_late_hud()`, the clipped `89` kept flickering (`None` vs `9`) across all 6 observation frames, so `same_battle_decision(previous, hud)` returned `False` on every pair and terminated with `battle observation unresolved without further input: hand not stable`.

## Key Changes

- **`server/gk/agent/lesson_hud.py`**: Widened `lesson_boxes()`'s `genki` ROI leftward from `x + 2.24*d` (`w = .40*d`) to `x + 2.08*d` (`w = .56*d`, preserving the same right boundary `2.64*d` and fail-closed `genki_w < round(.20*d)` check). Pure Python, zero hardcoded pixel coordinates or idol/card names, zero weakened guards.
- **`server/tests/agent/test_lesson_hud.py`**: Added:
  - `test_wave73j_lesson_boxes_genki_box_covers_short_stamina_bar_shield` (unit geometry, translation, and right-edge fail-closed guard),
  - `test_wave73j_lesson_genki_fail_closed_guards` (negative fail-closed tests for `same_battle_decision`, `unchanged_unselected_hand`, and `settled_preview_decision` on `genki=None` / mismatched `genki`),
  - `test_wave73j_saved_short_stamina_lesson_lift_replay` (`tmp_path`-isolated replay of `十王星南【赤裸々】-produce-lesson-1798663003.lift-1798663104447786358.jpg` + `.state.json`, asserting `genki == 89`, `exact_slots is True`, `same_battle_decision`, `corroborated_hud`, and `unchanged_unselected_hand`).

## Verification

- Saved-frame replay on both `十王星南【赤裸々】-produce-lesson-1798663003.lift-1798663104447786358.jpg` and `/tmp/speedrun_paused35.jpg`: both read `turns=4, hp=27, genki=89, score=112, exact_slots=True`, `same_battle_decision == True`, `corroborated_hud == True`, `unchanged_unselected_hand == 106.515`.
- Archived lesson lift regression check across 8 frames (`genki` = `0, 1, 3, 7, 10, 11, 17, 23`): all 8 exact and unchanged.
- `pytest server/tests/agent/test_lesson_hud.py server/tests/agent/test_late_hud.py -q`
- `python3 tools/check_policy_tags.py`
- `git diff --check`

## Next Steps

- Resume Speedrun Idol #5 (`十王星南【赤裸々】`) W14 `Viレッスン` Turn 5 via the guarded controller.
