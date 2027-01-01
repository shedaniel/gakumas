# Wave 77D — Align lesson extra-turn `max_turns` and recognize `0 +N → 0 +(N-1)` turn advances

## Goal

Fix the W12 `Vo.レッスン` T10 (`残りターン数 0 +2`) safe pause (`20270101-075624-初-legend-藤田ことね_ガラクタロード_`, `/tmp/live_paused22.jpg`, `/tmp/live_paused22_scene.json`) where advancing cleanly from `0 +3` to `0 +2` after `SKIP` + `はい` failed with `Failed: lesson counter stayed at 1 after turn end`, ensure rebuilt-from-HUD and resumed lessons align `m.s.max_turns` to the remaining `0 +N` extra turns, and harden orange `+2` matching against 4:2:0 JPEG chroma bleed (`hud-010.jpg`, `hud-011.jpg`).

## Commit SHA

Find with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-77d.md`.

## Root Cause

1. **Rebuilt-from-HUD lesson left `m.s.max_turns == total == 8` despite `lesson_extra_turns == 3`:** When `20270101-075624` resumed W12 `Vo.レッスン` at `残りターン数 0 +3`, `lesson_trace_fits` discarded the incompatible prior trace (`1798788907`, which had `clear_score=155, perfect_score=330` vs the SP dial `clear_score=190, perfect_score=400`), rebuilding a fresh mirror at `now=8, total=8, m.s.turn=8, m.s.max_turns=8` even though `hud["lesson_extra_turns"] == 3` showed 3 turns remained. As a result, both `search.evaluate` and `play_battle` thought T8 was the last turn (`m.s.max_turns == total == 8`), and the saved snapshot (`1798790232.state.json`) recorded `turn=8, max_turns=8, turn_over=True`, which also prevented Wave 77C's `_added_turn_target` (`if left != 1 or s.turn >= s.max_turns: return at`) from advancing `1798790232.state.json` on the subsequent `0 +2` resume.
2. **Lesson turn-end counter gate ignored `lesson_extra_turns` decrements (and didn't fail closed on stuck `+N → +N` when `max_turns > total`):** In `road.play_battle`, the lesson turn-end gate checked only `again["turns_left"] == turn_seen and not (turn_seen == 1 and m.s.max_turns > total)`. When `0 +3` advanced to `0 +2`, `turns_left` remained `1` under the added-turn dial contract and `m.s.max_turns == total == 8`, raising `Failed: lesson counter stayed at 1 after turn end` even though `lesson_extra_turns` decremented `3 → 2`. Conversely, checking only `m.s.max_turns > total` without comparing `prev_extra` vs `new_extra` would not fail closed if an extra turn genuinely stuck at `+2 → +2`.
3. **4:2:0 JPEG chroma bleed inside `+2` hollow (`hud-010.jpg`, `hud-011.jpg`):** On saved 540×960 evidence frames `hud-010.jpg` and `hud-011.jpg` (`残りターン数 0 +2`), 4:2:0 chroma subsampling bled `S=110` orange into the top hollow of `2` while keeping the bottom fringe row at `S=132` (`0.66 * peak`), defeating both raw and row-only matching in `lesson_hud._match_extra_digit` (`0.609 < 0.65`).

## Key Changes

- **`server/gk/agent/road.py`:**
  - Added shared helpers `_extend_max_turns(s, min_max_turns)` and `_align_lesson_extra_turns(s, hud)` and invoked `_align_lesson_extra_turns` in `play_battle` after trace resume (covering rebuilt-from-HUD and resumed lessons), on same-turn extra-turn updates, and via `_extend_max_turns` on added-turn advances.
  - Updated `_added_turn_target(s, at, left, extra_turns)` so when `left == 1` and `extra_turns >= 1`, a saved trace whose `s.max_turns` lacked those extra turns is extended to `(at + 1 if s.turn == at and s.turn_over else max(s.turn, at)) + extra_turns - 1` before advancing `m.end_turn()` — letting both `restore_state_snapshot` and `resume_mirror` advance `1798790232` (`turn=8, max_turns=8, turn_over=True`) cleanly to `turn=9, max_turns=10, turns_left=2, plays_left=1`.
  - Extracted `_lesson_turn_end_advanced(turn_seen, new_left, *, max_turns, total, prev_extra, new_extra, added_since_obs)` and tracked `(extra_seen, extra_seen_max_turns)` in `play_battle`. It accepts scheduled decrements, `1 +N → 0 +N` entry, and `0 +N → 0 +(N + added_since_obs - 1)` decrements (`+3 → +2`, `+2 → +1`) while failing closed (or rolling back a swallowed SKIP) on stuck `+2 → +2` / `+1 → +1` even when `m.s.max_turns > total`.
- **`server/gk/agent/lesson_hud.py`:**
  - Added a per-pixel `S * V >= 0.60 * peak` core-mask fallback in `_match_extra_digit` (requiring `>= 12` core pixels, `h >= 5, w >= 3`, and the same strict `_match_digit(..., min_score=.65, min_margin=.20)` gate), lifting `hud-010.jpg` / `hud-011.jpg` (`+2`) cleanly to `0.687` (margin `0.241`) while keeping non-digit blobs fail-closed (`33/33` frames across `075624`, `073217`, `live_paused21`, and `live_paused22` exact).
- **`server/tests/agent/test_road.py`, `server/tests/agent/test_lesson_hud.py`:**
  - Added hermetic unit & end-to-end `play_battle` regression tests for `_align_lesson_extra_turns`, `restore_state_snapshot` on `max_turns == turn`, `_lesson_turn_end_advanced`, `+3 → +2 → +1 → end` progression, fail-closed `+2 → +2`, swallowed SKIP retry on `0 +2`, chroma-subsampled `+2`, and `/tmp/live_paused22.jpg` `read_hud` replay.
- **`docs/display.md`, `docs/architecture.md`, `docs/waves/README.md`, `docs/waves/wave-77d.md`:** Documented the fix and chroma-bleed finding.

## Verification

- **Offline replay on `/tmp/live_paused22.jpg` + `/tmp/live_paused22_scene.json` + `20270101-075624-初-legend-藤田ことね_ガラクタロード_`:**
  - `produce._resume_stopped_lesson`: `True` (`week=12`, `stat='vo'`, `sp=True`, `lesson_limit_up=90`); `inspect_produce_screen == lesson_or_exam`; `lesson_sp_visible == True`.
  - Real RapidOCR `road.read_hud` on `/tmp/live_paused22.jpg`, `hud-010.jpg`, and `hud-011.jpg`: all three parse `turns_left=1, lesson_extra_turns=2, score=189, hp=33, genki=208, skip=True, select=False, exact_slots=True, hand=['眠気', '届いて！+', 'ラブリーウインク']`.
  - `lesson_trace_fits(1798790232, 8, 8, spec) == True`; `restore_state_snapshot` & `resume_mirror` both advance to `now=9, total=9, turn=9, max_turns=10, turns_left=2, turn_over=False, plays_left=1, imp=10, mot=25, tbuff={'half_cost': 1}`; `search.evaluate` ranks `届いて！+` (`1021.0`) and `drink:センブリソーダ` (`1105.0`) well past `PERFECT 400`.
  - `_lesson_turn_end_advanced`: `+2 → +1` passes (`True`), `+2 → +2` fails closed (`False`), `+3 → +2` passes (`True`), `+3 → +3` fails closed (`False`).
- **Unit tests & checks:** `pytest -q server/tests/agent/test_road.py server/tests/agent/test_lesson_hud.py server/tests/agent/test_resume_lesson.py`, `python3 tools/check_policy_tags.py`, and `git diff --check`.

## Next Steps

Resume W12 `Vo.レッスン` cleanly via `produce-play` with `resume_lesson=20270101-075624-初-legend-藤田ことね_ガラクタロード_` once integrated and deployed.
