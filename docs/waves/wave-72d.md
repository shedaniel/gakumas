# Wave 72D — Allow explicit `state.terminal_setup` when resuming `loadout=keep` campaigns

## Goal
Fix live pause on `20261230-113209-初-legend-花海咲季_Agitato_` (started with `loadout="keep"`, paused on W1 `drink_pick` with `wait_drink: unrecorded campaign formation`) so resuming with an explicit `loadout=<path>` hydrates `state.terminal_setup` and lets `terminal.setup_for()` use it when the origin checkpoint has `terminal_setup: None`, while remaining strictly fail-closed.

## Commit SHA
Pending commit on `t3/wave-72d-resume-keep-loadout-setup`.

## Root Cause
- When a campaign starts with `loadout="keep"`, the origin checkpoint records `idol="花海咲季【Agitato】"` and `terminal_setup=None`.
- In `server/gk/agent/terminal.py` (`setup_for`), the fallback `if not setup and not start_idol and isinstance(getattr(state, "terminal_setup", None), dict):` required `not start_idol`, so any origin with a non-empty `idol` ignored `state.terminal_setup` and raised `ValueError("unrecorded campaign formation")`.
- In `server/gk/agent/produce.py`, `_hydrate_state_from_loadout()` and its call site in `produce_play()` did not hydrate `state.terminal_setup` for a resumed campaign (`state.campaign_origin` set, `state.terminal_setup is None`) when an explicit `loadout=<path>` was provided.

## Key Changes
- **`server/gk/agent/terminal.py`** (pure Python, zero Rust changes, strictly fail-closed):
  - In `setup_for(state)`, when `not setup` and `isinstance(getattr(state, "terminal_setup", None), dict)`, accept `setup = state.terminal_setup` when `bool(state.idol)`, `(candidate.get("idol") or "").strip() == state.idol`, `(not start_idol or start_idol == state.idol)`, and `(not candidate_plan or not state.plan or candidate_plan == state.plan)`.
  - Preserves all downstream `idol_ok`, `run_id`, `dry_run`, `start_produce` evidence, recorded-origin precedence, archive fallback, and `expected_challenge` checks intact.
- **`server/gk/agent/produce.py`** (pure Python, zero Rust changes):
  - Extracted DRY helper `_is_explicit_loadout_arg(arg)` (`bool(arg) and arg not in ("auto", "keep")`) reused by `_loadout_path()`, `_hydrate_state_from_loadout()`, and `produce_play()`.
  - Hydrates `state.terminal_setup = dict(raw)` in `_hydrate_state_from_loadout()` strictly when `state.terminal_setup is None`, `state.campaign_origin` is set, `_is_explicit_loadout_arg(loadout_arg)` is true, and `raw`'s idol/plan match `state` (never overwriting an existing recorded `terminal_setup` and never hydrating on `loadout=auto` or `loadout=keep`).
- **`server/tests/agent/test_terminal.py`**:
  - Added `test_setup_for_allows_explicit_state_terminal_setup_on_keep_origin` (positive `loadout=keep` origin + matching `state.terminal_setup`, plus fail-closed negatives for wrong idol, wrong plan, missing `state.terminal_setup`, challenge mismatch, missing `start_produce` evidence, and recorded-origin precedence).
  - Added `test_hydrate_state_from_loadout_populates_terminal_setup_only_for_explicit_path` (explicit path hydration + `setup_for` integration, plus fail-closed negatives for `loadout=auto`/`keep`, existing recorded `terminal_setup`, and wrong-idol loadout).

## Verification / CRN Results
- `pytest server/tests/agent/test_terminal.py -k "keep_origin or explicit_path" -v`: `2 passed`.
- `pytest server/tests/agent/test_terminal.py -q`: `45 passed, 1 failed` (the 1 failure is the pre-existing live-data failure `test_wave69b_dedup_bit_exact_parity_with_rust_produce_terminal` due to `invalid memory 12` in `/media/gakumas/data/inventory/memories.json`).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps
Integrate into live `gk-actions` and resume `20261230-113209-初-legend-花海咲季_Agitato_` with an explicit `loadout=<path>` matching `花海咲季【Agitato】`.
