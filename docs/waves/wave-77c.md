# Wave 77C — Fix lesson extra-turn `残りターン数 0 +3` halo matching and added-turn resume

## Goal

Fix the W12 `Vo.レッスン` T9 safe pause (`20270101-073217-初-legend-藤田ことね_ガラクタロード_`, `/tmp/live_paused21.jpg`, `/tmp/live_paused21_scene.json`) where `残りターン数 0 +3` (3 extra turns granted by `私がスター` + doubled `伝われ～～～っ！`) read as `turns_left: 0` (`Failed: battle observation unresolved without further input: incomplete HUD (missing turns_left)`), and fix mid-battle `resume_lesson` state-snapshot / dial-ceiling alignment when resuming into multi-turn extra turns (`0 +3` after turn 8 ended with `turn_over=True`).

## Commit SHA

Find with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-77c.md`.

## Root Cause

1. **Anti-aliased top/bottom halo rows on bright orange `+3` shifted the `12×16` digit template match:** In `server/gk/agent/lesson_hud.py`, `_lesson_extra_turns` extracted orange connected components with `H ∈ [8, 32], S > 100, V > 150`. On `/tmp/live_paused21.jpg` (`残りターン数 0 +3`), both `+` (`(38, 12, 10, 10)`, `_is_plus_glyph=True`) and `3` (`(52, 10, 8, 15)`) were detected, but unlike scheduled turns `hud-009..020` (`V_peak ≈ 240`, `h=14`), the brighter `0 +3` glyph (`V_peak=255`, `S_core=184..207`) pushed two 1px dim anti-aliased fringe rows (`y=10` with `S_max=111, V_max=194` and `y=24` with `S_max=107, V_max=189`) across the orange mask. Stretching that 15px-tall halo-padded box into `12×16` shifted the `3` vertically inside the template box and dropped `cv2.matchTemplate` against `cards.DIGITS["3"]` from `0.830` (margin `0.191`) down to `0.619` (margin `0.147`), failing `_match_digit(..., min_score=.65, min_margin=.20)`. Even on scheduled `hud-010.jpg` (`6 +3`), the bottom fringe row (`S_max=127, V_max=204`) dipped `3` to `0.644`. With `_lesson_extra_turns` returning `0`, `lesson_turn` returned `base = 0`, which failed `observe_late_hud`'s `("turns_left", bool(hud.get("turns_left")))` check.
2. **Added-turn resume after a turn-ending snapshot (`turn_over=True`) stayed one turn behind with `plays_left=0` and oversized `total`:** On `20270101-073217-初-legend-藤田ことね_ガラクタロード_`, the saved `藤田ことね【ガラクタロード】-produce-lesson-1798788907.state.json` captured the end of T8 (`turn=8, max_turns=11, turn_over=True, plays_left=0, score=140, stamina=32, genki=105, impression=3, tbuff={"half_cost": 3}`). Under the added-turn dial contract (`0 +3` → `turns_left=1`, `now = lesson_position(1, 8) = 8`), `resume_rows(rows, 8, 1)` returned `at=8` (since no T9 row had been traced yet), so `restore_state_snapshot` skipped `m.end_turn()` (`8 < 8` is False), leaving `m.s` on T8 with `plays_left=0` and missing the T8→T9 end/start ticks (impression tick `140→143`, `夢みたいな現実+` replay trigger `genki 105→138`, `stamina 32→33`, `half_cost 3→2`). Furthermore, `play_battle` line 8922 set `total = max(m.s.max_turns, m.s.turn + (hud["turns_left"] or 1) - 1)`, which on a multi-extra-turn resume (`m.s.turn=9, max_turns=11, turns_left=1`) inflated `total` to `11`, causing line 9286 (`m.s.turn = total - hud["turns_left"] + 1`) to jump `m.s.turn` from `9` to `11` and break the T9→T10 `m.s.max_turns > total` gate.

## Key Changes

- **`server/gk/agent/lesson_hud.py`:**
  - Extracted `_match_extra_digit(crop_hsv, orange, box)` to match orange `+N` digit components cleanly: tries the direct masked-value match first, then trims dim top/bottom anti-aliased fringe rows whose row-max orange energy (`S * V`) is `< 0.60 * peak` (requiring `>= 5` core rows and an actual vertical trim) and re-checks against the same strict `_match_digit(..., min_score=.65, min_margin=.20)` gate. This raises `live_paused21.jpg` (`0 +3`) from `0.619` → `0.830` (margin `0.191`) and `hud-010.jpg` from `0.644` → `0.772` (margin `0.222`) while keeping plain `0`, non-meter exam dials, and halo-bordered non-digit blobs fail-closed.
  - Added `lesson_turn_extra(frame, regions, ocr) -> tuple[int | None, int]` returning `(1, N)` on `0 +N` (preserving the added-turn dial contract `turns_left=1` while surfacing the active extra-turn count `N`) and `(base, 0)` otherwise; kept `lesson_turn` as a one-line wrapper.
- **`server/gk/agent/road.py`:**
  - `_read_lesson_hud` records `lesson_extra_turns` in `hud` when `0 +N` is active.
  - Added shared `_added_turn_target(s, at, left, extra_turns)` reused by both `restore_state_snapshot` and `resume_mirror` (via `resume_from_trace`) so resuming at dial `1` with pending added turns (`s.turn < s.max_turns`) advances cleanly into `s.max_turns - extra_turns + 1` (or `at + 1` when `s.turn == at and s.turn_over`) without advancing mid-turn snapshots or non-added-turn dials.
  - Fixed `play_battle` post-resume `total` calculation (`total = m.s.turn + (hud["turns_left"] or 1) - 1`) so resuming on T9 of an 11-turn lesson keeps `total=9 < m.s.max_turns=11`, preserving `m.s.turn=9` (`turns_left=3`) and allowing T9→T10 (`0 +2`) and T10→T11 (`0 +1`) transitions.
- **`server/tests/agent/test_lesson_hud.py`, `server/tests/agent/test_road.py`:**
  - Added hermetic regression tests for halo-bordered `+3` (`0 +3`, `1 +3`, plain `0`, non-meter exam, non-digit halo blobs), live `/tmp/live_paused21.jpg` `read_hud` replay, and `restore_state_snapshot` / `_added_turn_target` across T9 (`0 +3`), T10 (`0 +2`), generic `turn_over=True`, mid-turn T8/T9 preservation, and `left != 1` fail-closed guards.
- **`docs/display.md`, `docs/waves/README.md`, `docs/waves/wave-77c.md`:** Documented the `0 +3` anti-aliased halo finding and Wave 77C fix.

## Verification

- **All 16 live evidence frames (`hud-006..hud-020` + `/tmp/live_paused21.jpg`):** `16/16` resolve the exact orange extra-turn suffix (`+1` on `hud-006..008`, `+3` on `hud-009..020` and `live_paused21.jpg`, score `0.762–0.830`).
- **End-to-end offline replay on `/tmp/live_paused21.jpg` + `/tmp/live_paused21_scene.json` against `20270101-073217-初-legend-藤田ことね_ガラクタロード_.json`:**
  - Real RapidOCR `road.read_hud`: `turns_left=1`, `lesson_extra_turns=3`, `score=143`, `hp=33`, `genki=138`, `skip=True`, `select=False`, `exact_slots=True`, `hand=['成長痛+', '止められない想い', '距離感の基本']`.
  - `produce_play` `resume_lesson` entry checks: `inspect_produce_screen == lesson_or_exam`, `_parse_battle_mode == (True, 12.0, None)`, `_resume_stopped_lesson == True` (`week=12`, `lesson_limit_up=90`, `stat='vo'`, `sp=False`).
  - `lesson_trace_fits == True`, `resume_from_trace` restored `state_snapshot` and advanced T8→T9 cleanly: `now=9, total=9, turn=9, max_turns=11, turns_left=3, plays_left=1, score=143, hp=33, genki=138, imp=2, mot=18, tbuff={'half_cost': 2}` — matching every single live HUD/status value to the exact integer — and `search.evaluate` ranked all 6 legal T9 actions cleanly.
- **Unit tests & checks:** `pytest -q server/tests/agent/test_road.py server/tests/agent/test_lesson_hud.py server/tests/agent/test_resume_lesson.py server/tests/agent/test_late_hud.py server/tests/agent/test_road_resume.py`, `python3 tools/check_policy_tags.py`, and `git diff --check`.

## Next Steps

Resume the paused W12 `Vo.レッスン` through the guarded controller (`produce-play` with `resume_lesson=20270101-073217-初-legend-藤田ことね_ガラクタロード_`) once merged and deployed.
