# Wave 61M: Exam Pile-Picker Resume & Space-Separated Icon Prefix Fix

## Goal

Unblock Run #21 (`20261228-141212-初-legend-葛城リーリヤ_Agitato_`) paused on W18 Final Exam Turn 1 inside an open `手札へ移動` (`初星黒酢`) pile-picker modal (`/tmp/run21_agitato_w18c_scene.json`) by:
1. Permanently handling single-character whitespace-separated OCR icon prefixes (e.g. `'个 手札へ移動'`, `'口 手札へ移動'`, `'↑ 手札へ移動'`) in `_pile_picker_title_op()`.
2. Extending fail-closed mid-modal pile-picker recovery (`_maybe_recover_open_pile_picker()`, `exam_trace_fits()`, and `exam_resume.verify()`) to Produce exams (`resume_exam`).

## Commit SHA

- Branch: `t3/wave-61m-exam-pile-picker-resume` (local commit; not pushed)

## Key Changes

- **`server/gk/agent/battle_targets.py`**:
  - Updated `_pile_picker_title_op()` to check single-character whitespace-separated prefixes (`raw.split(None, 1)` with `len(parts) == 2 and len(parts[0]) == 1` and exact `norm(parts[1])` match against `_PILE_PICKER_TITLES`) before falling back to `ocr_norm.strip_picker_icon_prefix(norm(raw), title)`. Preserves `el.kind in ("button", "text")`, `el.box[1] < 0.15`, and strict rejection of multi-char prefixes, body sentences, unspaced non-icon prefixes, and trailing suffixes.
- **`server/gk/agent/road.py`**:
  - Added `exam_trace_fits(path, now, total, spec)` next to `lesson_trace_fits()` to validate unfinished Produce exam traces (including Turn-1 zero-row `.state.json` continuity).
  - Parameterized `_maybe_recover_open_pile_picker()` (`is_lesson: bool = True`, optional `view`, `dry_run: bool = False`) to support both `resume_lesson` (`objective="lesson"`, `lesson_trace_windows`) and `resume_exam` (`objective="mean"`, `exam_trace_windows`, `produce-midterm`/`produce-final`), reusing `is_effect_line_name()` to skip corrupted P図鑑 effect-line tile labels (such as `パラメータ+13` for `飛躍`, `id=122`) while still requiring `verified_tiles > 0` and failing closed on any foreign card tile.
  - Wired `exam_trace_windows` recovery and `exam_trace_fits()` guard into `play_battle()`.
- **`server/gk/agent/exam_resume.py` & `server/gk/agent/produce.py`**:
  - Added `_exam_trace_windows()` and an `elif battle_targets.is_battle_pile_picker(first):` branch in `exam_resume.verify()` that validates (on `dry_run=True`, zero taps) or completes (on live runs) the open pile picker via `road._maybe_recover_open_pile_picker(..., is_lesson=False)` and sets `r.road_resumed = True` before normal returned-HUD + schedule verification.
  - Cleared stale `r.exam_trace_windows` in `_run_battle_handoff()` when not resuming a verified exam.
- **`server/tests/agent/test_road_drink_targets.py`**:
  - Added positive and fail-closed negative tests for single-char space-separated header prefixes, exam Turn-1 pile-picker recovery (with `パラメータ+13` tile), `exam_trace_fits()`, `resume_from_trace()`, and `produce_play(dry_run=True, resume_exam=...)`.

## Verification / Replay Results

- **Live Run #21 W18 Replay (isolated `TemporaryDirectory` copy of `/tmp/run21_agitato_w18c_scene.json`, Run #21 campaign JSONs, `current.json`, `.state.json`, `.config.json`):**
  - `battle_targets.pile_picker_modal(v)`: `confirm=('移動', 'primary')`, `20` grid tiles, `pile_picker_op(v) == 'hand_pick'`, `is_battle_pile_picker(v) == True`, `inspect_produce_screen(v).kind == 'lesson_or_exam'`.
  - `produce_play(dry_run=True, resume_exam="20261228-141212-初-legend-葛城リーリヤ_Agitato_")`: `"dry_run: matching interrupted exam checkpoint, schedule not opened"` (zero taps).
  - `_maybe_recover_open_pile_picker(..., is_lesson=False)`: succeeded, updated `.state.json`, `exam_trace_fits(trace_path, 1, 12, spec) == True`, `resume_from_trace()` restored Turn-1 post-drink `sim.State` (`hand` size 4, `初星黒酢` consumed, `double_cost=1`, `next_cost=(0, 2)`).
- **Tests & Checks:**
  - `pytest server/tests/agent/test_road_drink_targets.py server/tests/agent/test_drink_recovery.py -q` — passed.
  - `python3 tools/check_policy_tags.py` — passed.
  - `git diff --check` — clean.

## Next Steps

- Resume Run #21 live with `resume_exam="20261228-141212-初-legend-葛城リーリヤ_Agitato_"`.
