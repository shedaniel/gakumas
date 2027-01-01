# Wave 76Z — Fix lesson `CLEARまで` HP shadow and late-HUD missing-score diagnostics

## Goal and commit

Fix the W4 Vi.レッスン pause `battle observation unresolved without further input: incomplete or selected hand` on **藤田ことね【ガラクタロード】** (`20270101-055403-初-legend-藤田ことね_ガラクタロード_`, step 202, `/tmp/live_paused18.jpg`, `/tmp/live_paused18_scene.json`). Find this commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76z.md`.

## Root cause

Two linked bugs caused the pause:

1. **Why `last_battle_spec["clear_score"]` was `32` instead of `60`:**
   - In `/api/scene`, `button` elements precede `text` elements. On `/tmp/live_paused18_scene.json`, the circular lesson dial (`"60"`, `box=[0.3815, 0.0333, 0.2352, 0.1323]`) was `kind="button"`, while `"CLEARまで"` (`box=[0.4222, 0.0729, 0.1593, 0.0219]`) and top-right HP (`"32"`, `box=[0.7907, 0.1323, 0.0741, 0.0271]`) were consecutive `kind="text"` elements (with `"3ターン後"` absent between them).
   - Concatenating elements in list order inside Rust `parse_battle_hud` (`find_lesson_target_score`) produced `"... CLEARまで 32 ..."`, returning `clear_score=32.0`.
   - Both Rust (`classify.rs`) and Python (`produce.parse_battle_hud`) only invoked geometry-anchored dial recovery (`find_lesson_dial_target` / `_lesson_dial_target`) when `clear_score is None or clear_score < 20`. Because `32.0 >= 20`, the enclosing `"60"` dial was never consulted.
   - Inside `produce._run_battle_handoff`, `state.stamina` was `33` (pre-lesson schedule HP), so `eff_clear == state.stamina` (`32 == 33`) did not trigger, and `32.0` slipped inside `[0.5 * 60, 1.5 * 60] = [30, 90]`, saving `clear_score=32` (`perfect_score=210`) into `last_battle_spec`.
2. **Why `road.py` raised `incomplete or selected hand` on a clean 3-card unselected hand:**
   - In `road._read_lesson_hud`, reading the live dial (`left=60`) against `target=spec["clear_score"]=32` failed `0 <= left <= target` (`0 <= 60 <= 32` is `False`), leaving `hud["score"]=None` while `turns_left=8`, `hp=32`, `skip=True`, `select=False`, `exact_slots=True`, and all 3 cards (`眠気`, `止められない想い`, `ワクワクが止まらない+`) were cleanly read.
   - `road.wait_ready` rejected every read because `hud["score"] is None`, timed out after ~30s, and handed off to `road.observe_late_hud`, which collapsed missing scalar fields (`turns_left`, `score`, `hp`), hand errors, and stale timestamps into a single `"incomplete or selected hand"` reason string.

## Key changes

- **Anchor-relative standalone dial resolution (`server/gk/agent/produce.py`):**
  - Replaced fixed-margin `_lesson_dial_target` with anchor-relative `_lesson_dial_labels` + `_lesson_dial_target` (zero hardcoded coordinates) and shared `_resolve_lesson_dial_score` used by both `parse_battle_hud` and `inspect_produce_screen`.
  - Whenever `CLEARまで` / `PERFECTまで` appears as a standalone label element (no digits in its own text, positive box) and no single element carries an inline target, `_resolve_lesson_dial_score` strictly resolves via `_lesson_dial_target` (recovering enclosing/below dial `60.0` or returning `None` when absent so masterdata fills the exact tier—never accepting cross-element HP `32.0`).
  - Inline single-element targets (`CLEARまで 65`, `172 CLEARIで`, `クリア目標 100`) and exams are preserved unchanged.
- **Accurate fail-closed late-HUD diagnostics (`server/gk/agent/road.py`):**
  - In `observe_late_hud`, preserved the exact fail-closed rejection set while distinguishing `"stale scene"` (`tapped_at >= last_ts`), `"incomplete or selected hand"` (`not skip`, `select`, `hand_partial`, `not hand`), and `"incomplete HUD (missing ...)"` (`turns_left`, `score`, `hp`).
- **Hermetic regression tests (`server/tests/agent/test_produce.py`, `server/tests/agent/test_road.py`):**
  - Added `test_parse_battle_hud_prefers_anchored_dial_over_trailing_hp_text` (exact paused layout, missing-dial variant, translated anchor-relative layout, `PERFECTまで`, inline targets, and W4 `_run_battle_handoff` with Challenge items `+90`).
  - Added `test_observe_late_hud_reports_missing_score_distinct_from_hand_and_stays_fail_closed` (missing `score`, missing `turns_left`/`hp`, genuinely selected/partial/empty/missing-SKIP hands, stale scenes, and clean 2-read lesson settle).
- **Docs (`docs/display.md`, `docs/waves/README.md`, `docs/waves/wave-76z.md`):** Documented the `/api/scene` button-before-text dial shadow and Wave 76Z summary. (Follow-up: mirror standalone-dial precedence into Rust `crates/gk-produce-ui/src/screen/classify.rs` in the next Rust sync wave.)

## Verification

- **Offline live replay (`/tmp/live_paused18.jpg`, `/tmp/live_paused18_scene.json`, `20270101-055403-初-legend-藤田ことね_ガラクタロード_.json`):**
  - `parse_battle_hud(view)` → `clear_score=60.0, turns_left=8, is_lesson_cue=True` (and `clear_score=None` when `"60"` button is removed while HP `"32"` remains).
  - `inspect_produce_screen(view)` → `kind="lesson_or_exam", lesson_clear_target=60.0`.
  - Both fresh `_run_battle_handoff` and `_resume_stopped_lesson` + `_run_battle_handoff` resolve `clear_score=60.0, perfect_score=210.0`, and `road.wait_ready` settles `/tmp/live_paused18.jpg` cleanly (`score=0, turns_left=8, hp=32, hand=['眠気', '止められない想い', 'ワクワクが止まらない+'], exact_slots=True, hand_partial=False`).
- `pytest -q server/tests/agent/test_road.py server/tests/agent/test_battle_plate_shield.py`: **209 passed**.
- `pytest -q server/tests/agent/test_late_hud.py server/tests/agent/test_lesson_hud.py server/tests/agent/test_resume_lesson.py`: **104 passed**.
- `pytest -q server/tests/agent/test_produce.py -k "battle_hud or battle_handoff or lesson_dial or resume_stopped_lesson or parse_battle_mode or anchored_dial"`: **10 passed**.
- `python3 tools/check_policy_tags.py`: **89 policy IDs match the decision policy**.
- `git diff --check HEAD~1..HEAD`: clean.

## Next steps

Integrate to `main` and resume the live W4 Vi.レッスン run with `produce-play` (`resume_lesson="20270101-055403-初-legend-藤田ことね_ガラクタロード_"`).
