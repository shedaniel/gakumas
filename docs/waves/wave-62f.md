# Wave 62F — Hydrate `setup_rental_target` on fresh runs & unify `rental_picker`

## Goal
Fix why Live Run #23 (`20261228-182039-初-legend-葛城リーリヤ_Agitato_`) Step 16 (`03:21:51`) emitted `select top friend rental card (安楽椅子ニート)` and bypassed Wave 62B-1's target `rental_support` matcher (`s_card-3-0093` `長旅おつかれさま！`), leaving `setup_rental_target: None`, `setup_rental_actual: None`, and `terminal_setup.rental_support` out-of-sync.

## Commit SHA
`pending` (local branch `t3/wave-62f-rental-picker-setup-wizard`, not pushed)

## Root Cause
1. **Skipped loadout hydration on fresh runs (`produce.py:17514`):** `produce_play()` gated `_hydrate_state_from_loadout(state, loadout_arg, data_dir)` behind `if not state.idol or (not state.terminal_version and not state.campaign_origin and state.campaign_sources):`. On every fresh run with an explicit `--idol` (or auto-idol populated before `ProduceState` construction) and `campaign_sources=[]`, both sides evaluated to `False`, so `_hydrate_state_from_loadout()` never ran, `state.setup_rental_target` stayed `None`, and `state.terminal_setup` was still `None` until `start_produce`.
2. **Duplicate legacy `rental_picker` branch (`produce.py:12086–12135`):** With `target_spec is None`, `scout_scene()` fell into a separate inline legacy branch (`select top friend rental card ({pick.text})`) that duplicated `confirm_rental`, `filter_rental_plan`, and `stop_no_rental_card` instead of sharing one unified planner.

## Key Changes
- **Hydrate `setup_rental_target` reliably (`server/gk/agent/produce.py`):**
  - Updated `produce_play()`'s startup hydration guard to also run `_hydrate_state_from_loadout(state, loadout_arg, data_dir)` whenever `state.setup_rental_target is None and not state.setup_rental_verified`.
  - Added the same `setup_rental_target` hydration check in `_slot20_hook()` right after validating the idol-matched loadout on `step2_support`/`step3_memory` (covering runs where `state.idol` is discovered on `step1_idol`).
- **Unified DRY `_plan_rental_picker()` (`server/gk/agent/produce.py`):**
  - Extracted a single shared `_plan_rental_picker()` helper handling target `rental_support` matching, row inspection, bounded anchor-derived scrolling, fallback selection, `プラン適正` filter toggling, `stop_no_rental_card`, and `terminal_setup` sync — eliminating the duplicate legacy `select top friend rental card` branch.
- **Regression Test (`server/tests/agent/test_rental_picker.py`):**
  - Added `test_run23_step16_fresh_explicit_idol_hydrates_rental_target_and_matches` replaying Run #23's exact Step 16 scene through fresh `produce_play()` with explicit `idol="葛城リーリヤ【Agitato】"` and `loadout="auto"`, verifying `setup_rental_target` hydrates to `s_card-3-0093`, Step 16 plans `scroll_rental_picker` instead of tapping `安楽椅子ニート`, and the subsequent target row selection + confirmation syncs `terminal_setup["rental_support"]`.

## Verification
- Isolated live-scene replay on `/media/gakumas/data/produce/evidence/20261228-182039-初-legend-葛城リーリヤ_Agitato_/events.jsonl` line 152 (Step 16): hydrates `setup_rental_target = s_card-3-0093`, detects `header_rental_name='もうすぐ本番ですね'` (`header_matches_target=False`), sees both visible rows (`安楽椅子ニート`, `ひびの`) carry `素敵なお仕事`, and plans `scroll_rental_picker` `[0.5009, 0.7032] → [0.5009, 0.5072]`.
- `cd server && GK_DATA=/media/gakumas/data GK_PY_SO=... uv run --with pytest -- python -m pytest -q tests/agent/test_rental_picker.py tests/agent/test_produce.py -k "rental"` — `21 passed`.
- `python3 tools/check_policy_tags.py` — `81 policy IDs match the decision policy`.
- `git diff --check` — clean.

## Next Steps
- Run Critic review and merge/push to `origin/main` so the next live Agitato run selects `s_card-3-0093` (`長旅おつかれさま！`) and syncs `terminal_setup["rental_support"]`.
