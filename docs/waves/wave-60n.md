# Wave 60N — Fix Turn-1 `resume_lesson` pile-picker recovery without `.jsonl`/`.config.json` (Run #20 W4)

## Goal

Fix `_maybe_recover_open_pile_picker()` raising `Failed: resume_lesson pile picker: missing lesson trace or state snapshot` when a lesson pauses mid-modal on **Turn 1** before any action completes (Run #20 W4 `Vi.レッスン` T1 `初星黒酢`, paused run `20261227-225532-初-legend-葛城リーリヤ_Agitato_`).

## Commit SHA

`pending` (recorded on `t3/recover-turn-one-picker`; pure Python, zero Rust changes).

## Root Cause

At battle start, `play_battle()` already writes `/media/gakumas/data/road/current.json` and calls `save_battle_state(r, m.s, last_row_t=None, turns_left=...)` to persist `<trace>.state.json` (`葛城リーリヤ【Agitato】-produce-lesson-1798411510.state.json`, `turn=1`, `last_row_t=null`, full `sim.State`). However, `<trace>.jsonl` and `<trace>.config.json` were only created inside `trace()` on the first completed action. When the very first Turn-1 action (`初星黒酢`) paused inside the pile-picker modal before completing:

1. `_maybe_recover_open_pile_picker()` strictly required `path.is_file() and snap_path.is_file() and state_snap_path.is_file()`, failing closed immediately even though `<trace>.state.json` and `current.json` were both present and inside `lesson_trace_windows`.
2. Even after modal recovery succeeded on Turn 1, `play_battle()` needed `r.road_resumed = True` and `lesson_trace_fits()` support for a Turn-1 zero-row `<trace>.state.json` so `resume_from_trace()` restores the post-drink `sim.State` (preserving `初星黒酢`'s `double_cost=1` and `next_cost=(0, 2)`).

## Key Changes

- **[server/gk/agent/road.py](../../server/gk/agent/road.py):**
  - **Forward fix:** Extracted shared `_save_trace_config(r, trace_path)` (atomic temp-file write from `r.road_saved`), called both at battle start alongside `save_battle_state()` (when `not resumed`) and inside `trace()` on the first row (DRY, no duplicate config writes).
  - **Turn-1 mid-modal recovery:** Updated `_maybe_recover_open_pile_picker()` to require `state_snap_path.is_file()` always and `snap_path.is_file()` whenever `rows` is non-empty, while allowing Turn-1 zero-row pauses (`not rows`, `snap_meta["turn"] == 1`, `snap_meta["last_row_t"] is None`) to validate window/identity from `.config.json` when present or strictly from `current.json` (`cur["t"]` in `windows`) + `<trace>.state.json` (`snap_meta["t"]` in `windows`, `state["is_lesson"]`, `state["turn"] == 1`, `state["max_turns"] == len(expected_turns)`, `state["turn_types"] == expected_turns`) when `.config.json` is not yet on disk.
  - **Post-recovery Turn-1 continuity:** Set `r.road_resumed = True` in `play_battle()` when `_maybe_recover_open_pile_picker()` returns `True`, and updated `lesson_trace_fits()` so `now == 1` with zero trace rows accepts a matching unfinished `<trace>.state.json` (`turn == 1`, `last_row_t is None`, `is_lesson`, `max_turns == total`, matching `clear_score`/`perfect_score`; `now > 1` remains unchanged).
- **[server/tests/agent/test_road_drink_targets.py](../../server/tests/agent/test_road_drink_targets.py):**
  - Added `test_turn1_pile_picker_recovery_without_jsonl_or_config_and_fail_closed` covering Run #20's exact Turn-1 `.state.json`-only layout, forward-fix `.config.json` + `.state.json` layout, `lesson_trace_fits(now=1)` continuity, and fail-closed rejections (missing `.state.json`, non-empty `.jsonl` without `.config.json`, `turn != 1` / non-null `last_row_t`, out-of-window timestamps, wrong `turn_types` / `is_lesson=False`, foreign modal tile).

## Verification

- **Live Run #20 W4 replay (`/tmp/run20_agitato_w4_scene.json` + read-only copy of `/media/gakumas/data/road/current.json` and `葛城リーリヤ【Agitato】-produce-lesson-1798411510.state.json`, real `trace_windows` from `20261227-225532-初-legend-葛城リーリヤ_Agitato_`):**
  - `_maybe_recover_open_pile_picker()` → `True`, step `lesson resume: completing open 初星黒酢 pile picker -> ひと呼吸`, tap `('移動', (0.3259, 0.8771, 0.3519, 0.0583))`.
  - Post-recovery snapshot: `hand=['エキサイト', 'ステップの基本', 'タイミングの基本', 'ひと呼吸']`, `drinks=['センブリソーダ', None]`, `tbuff={'double_cost': 1}`, `next_cost=(0, 2)`, `lesson_trace_fits(now=1) == True`.
- **Targeted pytest:** `test_road_drink_targets.py` + `test_drink_recovery.py` + `test_lesson_hud.py` → `155 passed`.
- **Policy & diff checks:** `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`), `git diff --check` clean.

## Next Steps

- Resume Run #20 W4 via guarded `resume_lesson` using run ID `20261227-225532-初-legend-葛城リーリヤ_Agitato_`.
