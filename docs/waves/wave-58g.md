# Wave 58G — Fix Swallowed Lesson `SKIP` False-Landing & Passive Pre-Lesson Resume (Run #17 W4 T6)

## 1. Goal

Diagnose and fix Live Run #17 (`20261227-010054-初-legend-葛城リーリヤ_Agitato_`) W4 Dance SP Lesson T6 (`turns_left=3`) failure (`Failed: lesson counter stayed at 3 after turn end`) after tapping `SKIP` (`end this turn (SKIP)`), and verify read-only that `campaign_state.restore` + `_resume_stopped_lesson` + `restore_state_snapshot` cleanly recover W4 Dance SP Lesson T6 from the paused frame/scene and battle state snapshot.

## 2. Commit SHA

`pending` (recorded in git history on `t3/fix-lesson-skip-verification`)

## 3. Root Cause & Key Changes

### Root Cause
1. **Swallowed `SKIP` false-landing (`server/gk/agent/road.py` `_landed`):** On W4 Dance SP Lesson T6 (`turns_left=3`, `hp=32`, `score=143`), `大胆不敵` crossed the CLEAR threshold (`85 → 143`) with 1 play left (`もう一枚使用できます`) and triggered the CLEAR celebration camera close-up (`hud-039.png`). At `1798334163.146`, `tap_battle_skip` tapped `SKIP` (`box=[0.8704, 0.5813, 0.1037, 0.0583]`, identical to T1/T3/T4 where `SKIP` opened the `ターン終了` confirm modal), but the tap was swallowed during the camera transition back to the studio idle view (`hud-040.png`). `_landed()` trusted local `_skip_visible == False` across a `0.08 s` follow-up frame with 0 OCR calls and returned `True` after `0.77 s`, causing `play_battle` to commit `sim.apply(m.s, sim.REST, m.rng)` (`turn_over=True`, `stamina: 32 → 34`) without retrying `tap_battle_skip`.
2. **No mirror rollback on swallowed `SKIP` (`server/gk/agent/road.py` `play_battle`):** On the next iteration, two settled `wait_ready` passes (`hud-040.png`..`hud-045.png`) confirmed `turns_left=3`, `hp=32`, `score=143`, `genki=0`, `skip=True`, and the exact same 3-card hand (`['眠気', 'なりきりデビル+', '視線の基本']`). Because `played_nothing` excludes `"SKIP"` (so `"SKIP"` is never added to `refused`), `play_battle` treated the unchanged counter as a stuck lesson dial and immediately raised `Failed("lesson counter stayed at 3 after turn end")`.
3. **Passive `scenario_select` transition blocked `_resume_stopped_lesson` (`server/gk/agent/produce.py` `_pre_lesson_transition`):** Read-only recovery verification revealed that steps 157, 158, and 160 in Run #17's W4 entry history were passive (`planned_tap=None`) `scenario_select` transition misclassifications between `confirm_selected` (`Da.レッスン`) and `lesson_or_exam`, causing `_pre_lesson_transition()` (and therefore `_resume_stopped_lesson()`) to return `False`.

### Key Changes (Pure Python — Zero Rust Changes, Zero Hardcoded Names/Coords)
- **`server/gk/agent/road.py`:**
  - Extended `_landed(..., is_skip: bool = False)` and added `_check_landed()` (preserving the 3-argument `landed(r, names, sig)` signature for monkeypatched tests): when `is_skip=True`, a local `_skip_visible == False` transition waits `0.25 s` and confirms via `read_hud` that `not hud["skip"]` (modal/animation) or `turns_left < sig[1]` before returning `True`; if `SKIP` is still visible on the same turn, it disables local fast-exit and returns `False` so the existing 3-attempt loop retries `tap_battle_skip`.
  - Added `_skip_swallowed(tapped, hud, pre)` and `MAX_SKIP_SWALLOWS = 2`: when a post-`SKIP` settled HUD remains on `turn_seen` with `skip=True`, `hand_partial=False`, identical hand, and unchanged `score`/`hp`/`genki`, `play_battle` rolls back `m.s = check[0]`, drops stale search-ahead, logs a warning, and retries cleanly (bounded to `MAX_SKIP_SWALLOWS` per turn, strictly fail-closed on any HUD/hand change or retry exhaustion).
- **`server/gk/agent/produce.py`:**
  - Allowed passive (`planned_tap=None`) `scenario_select` observations in `_pre_lesson_transition()` while continuing to reject any tapped `scenario_select` event.
- **Tests:**
  - Added `test_landed_skip_requires_hud_confirmation_after_transient_skip_flicker`, `test_skip_swallowed_predicate_positive_and_fail_closed`, and `test_play_battle_lesson_swallowed_skip_recovers_and_bounds_retries` in `server/tests/agent/test_road.py`.
  - Added `test_resume_stopped_lesson_allows_passive_scenario_select_transition_and_rejects_tapped` in `server/tests/agent/test_resume_lesson.py`.

## 4. Verification Results

- **Read-only Run #17 W4 T6 recovery replay:**
  - `campaign_state.restore(data_dir, target, expected_id="20261227-010054-初-legend-葛城リーリヤ_Agitato_", interrupted_battle=True)` → restored (`week=4`, `deck=15`).
  - `produce._resume_stopped_lesson(data_dir, target, "20261227-010054-初-legend-葛城リーリヤ_Agitato_")` → `True` (`resume_lesson={'kind': 'lesson', 'stat': 'da', 'sp': True, 'lesson_limit_up': 90, 'verified_intro': True, ...}`).
  - `/tmp/run17_agitato_live_scene.json` → `inspect_produce_screen == "lesson_or_exam"`, `_parse_battle_mode == (True, None, 32.0)`, `battle_skip_button` found at `(0.8704, 0.5813, 0.1037, 0.0583)`.
  - `road.restore_state_snapshot(m, snap_meta, rows, 6, 3)` on `葛城リーリヤ【Agitato】-produce-lesson-1798334065.state.json` → `14` (`turn=6, turn_over=False, plays_left=1, score=143, focus=15, good=20, hand=['眠気', 'なりきりデビル+', '視線の基本']`).
- **Targeted pytests:** `test_road*.py` + `test_resume_lesson.py` + `test_live_loop.py` + `test_scripted_play.py` — `239 passed`.
- **Policy & diff checks:** `python3 tools/check_policy_tags.py` clean; `git diff --check` clean.

## 5. Next Steps

- Integrate `t3/fix-lesson-skip-verification`, restart `gk-actions`, and resume Run #17 W4 Dance SP Lesson T6 via guarded `resume_lesson="20261227-010054-初-legend-葛城リーリヤ_Agitato_"`.
