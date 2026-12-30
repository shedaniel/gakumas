# Wave 71K: Fix Lesson Extra-Turn `残りターン数 0 +2` Bold Orange Glyph Matching (Run #30)

## Goal

Root-cause and fix Live Run #30 Step 152 (`20261230-040904-初-legend-藤田ことね_ガラクタロード_`, W4 SP Da.レッスン, `/tmp/run30_kotone_paused9.jpg`, `/tmp/run30_kotone_paused9_scene.json`) pausing after 64s with `Failed: battle observation unresolved without further input: incomplete or selected hand` when the top-left `残りターン数` badge showed `0 +2`, and verify clean resume of the parked lesson.

## Root Cause

1. **Bold orange `+2` subscript rejected by `_match_digit`:** `lesson_hud.lesson_turn()` already implements the added-turn dial contract (`0 +N -> 1` so `road.py`'s `lesson_position()`, `held_dial_is_added_turn(1, 1)`, `lesson_trace_fits()`, and `restore_state_snapshot()` remain consistent across extra turns, while scheduled turns `N +k` keep `N` and plain `0` stays `0`). On `/tmp/run30_kotone_paused9.jpg`, `_lesson_extra_turns()` correctly located the orange `+` (`_is_plus_glyph == True`) and the adjacent 10×14 orange `2` glyph, but binarizing the orange mask (`orange * 255`) thickened the anti-aliased halo around the bold subscript font so `cv2.matchTemplate` against `cards.DIGITS["2"]` scored `0.695` (margin `0.256` over `'7'` at `0.439`), just below `_match_digit`'s `.74` threshold.
2. **Cascade into 64s stall:** `_lesson_extra_turns()` returned `0`, so `lesson_turn()` returned `0` (`turns_left: 0`). `_wait_ready()` rejected every read on `if not hud["turns_left"]:` for 60s, logged `battle transition needs fresh independent observations`, and `observe_late_hud()` rejected all 6 fresh reads on `if not hud.get("turns_left"):` with `reason="incomplete or selected hand"`.
3. **Resume parameter note:** For an interrupted in-battle lesson parked on `lesson_or_exam` (`20261230-040904-初-legend-藤田ことね_ガラクタロード_`), `produce_play` resumes via `resume_lesson="20261230-040904-初-legend-藤田ことね_ガラクタロード_"` (with `idol="藤田ことね【ガラクタロード】"` and `plan="ロジック"`), which calls `_parse_battle_mode()` and `_resume_stopped_lesson()` (verified `True`) and restores the W4 lesson trace/snapshot (`lesson_trace_fits == True`).

## Commit SHA

`pending` (branch `t3/wave-71k-extra-turn-hud`)

## Key Changes

- `server/gk/agent/lesson_hud.py`:
  - Added optional `min_score: float = .74, min_margin: float = .25` parameters to `_match_digit()` (preserving the default strict gate for all other callers).
  - Updated `_lesson_extra_turns()` to preserve orange HSV value intensity (`np.where(orange > 0, hsv[:, :, 2], 0)`) resized with `cv2.INTER_LINEAR` (raising live `+2` correlation from `0.695` to `0.736`, margin `0.257`) and match against `cards.DIGITS` with `min_score=.65, min_margin=.20` strictly after `_is_plus_glyph()` confirms the adjacent orange `+` cross inside the lesson `残りターン数` pill.
- `server/tests/agent/test_lesson_hud.py`:
  - Added `test_lesson_turn_extra_turn_bold_antialiased_plus_two_and_fail_closed` covering the live Run #30 `0 +2` bold glyph silhouette, `1 +2` scheduled countdown preservation, `road.lesson_position` / `road.held_dial_is_added_turn` transition acceptance, and strict fail-closed rejection of non-digit orange blobs after `+`.

## Verification

- **Saved-frame replay (`/tmp/run30_kotone_paused9.jpg` + `/tmp/run30_kotone_paused9_scene.json`):**
  - `_lesson_extra_turns(f, regions) == 2`, `lesson_turn(f, regions, 0) == 1`, `lesson_turn(f, regions, None) == 1`
  - `road.read_hud()` returns `turns_left=1, score=89, hp=17, skip=True, hand=[('えいえいおー+', 108.0), ('距離感の基本+', 269.0), ('励まし', 432.5)]`
  - `road.lesson_position(1, total=8, previous=1) == 8`, `road.held_dial_is_added_turn(1, 1) == True`
  - `road.lesson_trace_fits()` on the real Run #30 W4 trace (`藤田ことね【ガラクタロード】-produce-lesson-1798604178.jsonl`) returns `True`
  - `produce._parse_battle_mode()` returns `(True, None, 161.0)` and `produce._resume_stopped_lesson()` returns `True` for `20261230-040904-初-legend-藤田ことね_ガラクタロード_`
- **Tests & Checks:**
  - `pytest server/tests/agent/test_lesson_hud.py server/tests/agent/test_late_hud.py -q`: `91 passed`
  - `python3 tools/check_policy_tags.py`: passed
  - `git diff --check`: clean

## Next Steps

- Resume Live Run #30 W4 SP Da.レッスン via `produce-play` with `resume_lesson="20261230-040904-初-legend-藤田ことね_ガラクタロード_"` (pure Python change; no `libgk_py.so` rebuild required).
