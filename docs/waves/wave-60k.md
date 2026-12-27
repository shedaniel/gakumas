# Wave 60K — Fix `resume_lesson` Pre-Check on Selected `手札へ移動` Pile-Picker Modal

## Goal

Fix the Run #19 W16 `Vi SPレッスン` T4 `resume_lesson` abort (`stopped safely: cannot resume a lesson without a live lesson HUD`) when resuming while a card (`ひと呼吸+`) is already selected inside the `手札へ移動` battle pile-picker modal (`/tmp/run19_agitato_w16c_end.jpg`, `/tmp/run19_agitato_w16c_scene.json`).

## Commit SHA

Pending commit (local branch `t3/fix-selected-pile-resume`; not pushed).

## Root Cause

- On `/tmp/run19_agitato_w16_scene.json` (unselected `手札へ移動`), Rust `gk-produce-ui::screen::inspect_produce_screen` fell through to `unknown`, so Wave 60J's `if not danger.dangerous and kind == "unknown": if battle_targets.is_battle_pile_picker(v): ...` override in `server/gk/agent/produce.py` promoted it to `lesson_or_exam` (`cues=("pile_picker",)`).
- On `/tmp/run19_agitato_w16c_scene.json` (selected `ひと呼吸+`), the top white card-preview panel displays effect text (`好調4ターン`, `集中+5`, `レッスン中1回`), which matched `matches_event_delta_re` in `crates/gk-produce-ui/src/screen/classify.rs` and caused Rust to return `kind="event_choice"`.
- Because `produce.inspect_produce_screen()` only checked `battle_targets.is_battle_pile_picker(v)` when `kind == "unknown"`, it left `kind="event_choice"`, tripping the `resume_lesson` pre-check (`first_info.kind != "lesson_or_exam"`) at `server/gk/agent/produce.py:15943`.

## Key Changes

- **`server/gk/agent/produce.py`**:
  - Relaxed the `battle_targets.is_battle_pile_picker(v)` gate in `inspect_produce_screen()` from `kind == "unknown"` to `kind != "lesson_or_exam"` (still strictly guarded by `not danger.dangerous` and `battle_targets.is_battle_pile_picker(v)`'s fail-closed title/zone-header + unique confirm + card-tile + no-dialog/no-SKIP checks).
- **`server/tests/agent/test_road_drink_targets.py`**:
  - Added `test_resume_lesson_precheck_selected_pile_picker_and_rejects_non_lesson_screens` covering exact `/tmp/run19_agitato_w16c_scene.json` layout replay (`inspect_produce_screen`, `_parse_battle_mode`, and `produce_play(resume_lesson=...)` pre-check) plus fail-closed negative rejections for Home/lobby, weekly schedule map, normal `event_choice`, and `最終試験` exam screens.

## Verification

- **Live saved scene replay (`/tmp/run19_agitato_w16c_scene.json` & `/tmp/run19_agitato_w16_scene.json`)**:
  - `battle_targets.is_battle_pile_picker(v)` → `True` (both).
  - `produce.inspect_produce_screen(v)` → `lesson_or_exam`, `cues=('pile_picker',)`, `summary='battle pile picker modal'` (both).
  - `produce._parse_battle_mode(v, state)` → `(True, None, None)` (both).
  - `battle_targets.pile_picker_modal(v)` on `w16c` → `('移動', 'primary', 16)`; `pile_picker_selection_matches(v, "ひと呼吸+")` → `True`; `pile_picker_selection_matches(v, "ひと呼吸", allow_base_match=True)` → `True`.
- **Tests & Checks**:
  - `pytest server/tests/agent/test_road_drink_targets.py server/tests/agent/test_w7_recovery.py -q`: `77 passed, 5 skipped`.
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.
  - Rust modified: **No** (pure Python).

## Next Steps

- Resume Run #19 via `produce-play` with `resume_lesson="20261227-205945-初-legend-葛城リーリヤ_Agitato_"` to confirm `ひと呼吸+` in the open `手札へ移動` modal and finish W16 `Vi SPレッスン`.
