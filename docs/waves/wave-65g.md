# Wave 65G — Fix post-`consult` exit `unknown` transition abort (Run #25 W13→W14)

## Goal

Fix the Live Run #25 (`20261229-022625-初-legend-葛城リーリヤ_Agitato_`) W13→W14 post-`consult` Step 90 abort (`Unknown screen limit reached (4/4) · unclassified scene (明日までに | 提出！ | 16:00 | 17:00)`) in pure Python (zero Rust changes, zero hardcoded poster strings/coordinates) while keeping genuinely stuck unknown screens and interactive/dialog/danger unknown screens strictly fail-closed.

## Commit SHA

Committed locally on `t3/wave-65g-post-consult-transition-unknown` (pending push by orchestrator).

## Root Cause

In Live Run #25 W13 `相談`:
1. Step 83 (`screen="consult"`) tapped `終了` (`rec_best.kind == "exit"`), which armed `post_action_transition = True`.
2. Step 84 observed `screen="consult"` again while the exit animation was starting, returning `planned_tap=None` with `recommendation={"action": "wait_shop_transition", ...}`. In `produce_play()`, the non-`unknown` reset unconditionally cleared `post_action_transition = False` and `post_skip_transition = False` even on settling wait frames.
3. Steps 85–86 saw `unknown` frames with HUD markers (`wait_kind="in-produce transition"`, `hud_transition_streak=2`).
4. Steps 87–90 saw the buttonless classroom background art (`明日までに | 提出！ | 16:00 | 17:00`, `text`/`timer` only, no `button`/`tile`, no `dialog`, not `danger`) for **2.58s** (`1798511797.50` → `1798511800.11`) with Wave 63A-2 GPU `/api/scene` (~0.6s/call). Because Step 84 had wiped `post_action_transition` and `post_buttonless_transition` did not bridge `hud_transition_streak > 0`, `post_transition_grace` evaluated to `False` and aborted at `UNKNOWN_STRICT_MAX_RETRIES` (`4/4`) before the ~3.5s week-advance animation reached W14 `week_schedule`.

## Key Changes

- **`server/gk/agent/produce.py`** (pure Python, zero Rust changes):
  - Extracted shared `_SETTLING_WAIT_ACTIONS: frozenset[str]` (reused by both the non-`unknown` reset and `settling` streak check) and preserved `post_action_transition` / `post_skip_transition` when `planned_tap is None` and `rec_action in _SETTLING_WAIT_ACTIONS` (e.g., `wait_shop_transition`), clearing them normally on all non-settling screens.
  - Bridged `hud_transition_streak > 0` into `post_buttonless_transition = (post_action_transition or hud_transition_streak > 0) and not has_interactive_controls` so buttonless fade-out frames immediately following an `in-produce transition` also receive the bounded `post-action transition` grace (`UNKNOWN_POST_LOADING_MIN_ELAPSED_S = 8.0s` / `UNKNOWN_POST_LOADING_MAX_RETRIES = 27`, frame-diff gated) while remaining strictly fail-closed on `v.dialog`, `danger.dangerous`, interactive `button`/`tile` elements, `_has_system_interrupt_text`, and prolonged stuck unknown screens (`>= 8.0s`).
- **`server/tests/agent/test_produce.py`**:
  - Added `test_wave65g_post_consult_exit_wait_shop_and_classroom_transition_survives` (replays Run #25 Steps 83–90 + W14 `week_schedule`, plus standalone `hud_transition_streak > 0` → classroom fade-in).
  - Added `test_wave65g_post_consult_stuck_unknown_and_interactive_unknown_stop_fail_closed` (prolonged `>= 8.0s` stuck buttonless unknown and interactive `button` unknown after `consult` exit + `wait_shop_transition` both stop fail-closed).

## Verification

- Targeted pytest (`server/tests/agent/test_produce.py -k "wave65g or unknown"`): **9 passed, 316 deselected**.
- Isolated `tmp_path` replay of `resume_campaign="20261229-022625-初-legend-葛城リーリヤ_Agitato_"` against `/tmp/run25_agitato_paused4_scene.json` (zero writes to `/media/gakumas/data/produce/runs/`):
  - `dry_run=1` → `dry_run: matching campaign checkpoint`
  - `dry_run=0` → cleanly resumes W14 `week_schedule` (`week=14`, `stamina=36`, `p_points=45`, `stats={'vo': 604, 'da': 1172, 'vi': 922}`).
- `python3 tools/check_policy_tags.py` and `git diff --check`: clean.

## Next Steps

- Orchestrator restarts `gk-actions` (no Rust rebuild needed) and resumes Live Run #25 on W14 `week_schedule`.
