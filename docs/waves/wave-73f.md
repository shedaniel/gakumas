# Wave 73F — Fix dim `タップして次へ` prompt on `popup_reward`

## 1. Goal

Root-cause and fix Speedrun Idol #5 (`十王星南【赤裸々】`) W10 Midterm Exam pre-battle summary pause (`step 148: stopped safely: screen=popup_reward had no planned tap 4 times`) where `タップして次へ` was sampled with `kind="button", state="dim", badge=true, fill=[142, 41, 42]`.

## 2. Commit SHA

`pending` (branch `t3/wave-73f-dim-tap-next-popup`)

## 3. Root Cause & Key Changes

- **Evidence:** `/tmp/speedrun_paused31.{jpg,json}`, `/media/gakumas/data/produce/runs/20261230-193754-初-legend-十王星南_赤裸々_.jsonl` (steps 145–148).
- **Root cause:** On the Midterm Exam pre-battle summary banner (`審查基準`, `位以上`, `294 / 792%`, `723 / 1185%`, `824 / 1689%`), `タップして次へ` is a passive white text prompt rendered directly over the idol's dark-red dress (`fill=[142, 41, 42]`), so perception classified it as `button(state="dim", badge=True)`. `scout_scene()` correctly planned `dismiss_popup` targeting `タップして次へ`, but `_scout_live_scene()` then called `_anchored_tap(v, tap)` which rejects `state="dim"` buttons, stripping `planned_tap` to `None` 4 consecutive times.
- **Changes (pure Python, zero Rust changes, zero hardcoded names/coords):**
  - `server/gk/agent/produce.py`:
    - Added strictly fail-closed `_anchored_tap_to_next_prompt(v, tap)` matching the existing `_anchored_dialogue_control` / `_anchored_home_resume_control` pattern: verifies `not v.dialog`, `_is_tap_to_next_text(label)`, no `drag_to`/`retry_point`, and a unique (`len == 1`) `kind in ("button", "text")`, `state != "disabled"` anchor at `e.centre`.
    - Wired `_anchored_tap_to_next_prompt(v, tap)` in `_scout_live_scene()` strictly when `screen == "popup_reward"`, `action == "dismiss_popup"`, `not v.dialog`, `not danger.dangerous`, and `not _is_blocked_reward_view(v)`.
  - `server/tests/agent/test_produce.py`:
    - Added parametrized unit test (`test_wave73f_dim_tap_to_next_prompt_allowed_on_popup_reward`), 6 fail-closed negative checks (`test_wave73f_dim_tap_to_next_prompt_fail_closed`: `disabled`, non-prompt dim button, active `dialog`, danger cue, blocked reward control, duplicate/offset/drag/retry), and `tmp_path`-isolated saved-frame replay (`test_wave73f_paused31_saved_frame_replay`) with `campaign_state.restore()` and `ProduceGuard().check_tap() == "allow"`.

## 4. Verification

- `test_produce.py -k "popup_reward or tap_next or wave73f"`: `18 passed, 381 deselected` (including `paused31` replay + 3 parametrized unit + 6 fail-closed negatives).
- `python3 tools/check_policy_tags.py`: passed.
- `git diff --check`: clean.

## 5. Next Steps

- Critic review and push to `origin/main`, while live speedrun continues W10 → Idols #6–#9.
