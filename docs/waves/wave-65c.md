# Wave 65C — Prioritized `rental_support_fallbacks` in `rental_picker`

## Goal

When `loadout_*.json` specifies an optional ordered `"rental_support_fallbacks": ["s_card-...", ...]` list and the primary `rental_support` target (e.g. `s_card-3-0093`) is absent from the friend list after exhausting the primary pass and Wave 65A's bounded `リスト更新` refreshes, automatically select the highest-priority fallback present in the friend list instead of settling for the game's pre-selected `0099`, verify the selected header card, confirm `決定`, and sync `state.terminal_setup["rental_support"]` — in pure Python with zero Rust changes and zero hardcoded card names/coordinates.

## Commit SHA

- `pending` (branch `t3/wave-65c-rental-support-fallbacks`, pure Python — zero Rust modifications)

## Key Changes

- **`server/gk/agent/produce.py`:**
  - Added `ProduceState.setup_rental_fallbacks` (serialized in `to_dict()`/`from_dict()`) plus transient per-visit `setup_rental_seen_fallback_ids` and `setup_rental_fallback_target` (cleared on `refresh_rental_picker` and `_reset_rental_search_state()`).
  - Extracted shared DRY `_RentalTargetInfo`, `_build_rental_target_info()`, `_resolve_rental_support_fallbacks()` (reusing `_resolve_support_record()` and `_build_rental_setup_entry()`, deduplicating and skipping invalid/primary entries fail-closed), `_rental_header_matches()`, `_rental_row_matches()`, and `_rental_row_contradicts()`.
  - Hydrated `state.setup_rental_fallbacks` from optional `loadout.get("rental_support_fallbacks")` in `_hydrate_state_from_loadout()`.
  - Extended `_rental_list_swipe(v, *, up=False)` (and wired `direction == "up"` into `_scout_live_scene()` and the loop-detector scroll tag) to support strictly anchor-derived upward scrolling when a higher-priority fallback was seen earlier in the final pass.
  - Updated `_plan_rental_picker()` so primary target search + bounded `リスト更新` refreshes (`RENTAL_PICKER_MAX_REFRESHES = 2`) stay 100% unchanged; during the primary pass, visible fallback IDs on the current friend list are tracked (`setup_rental_seen_fallback_ids`, cleared on refresh). Only once primary search + refreshes exhaust does it promote the highest-priority seen fallback, select it (immediately if visible on the current viewport, else via bounded upward scroll capped at `RENTAL_PICKER_MAX_SCROLLS` with zero extra refreshes), verify the selected header via `_rental_header_matches()`, confirm `決定`, log a `WARNING`, and sync `terminal_setup["rental_support"]`. When primary and all fallbacks are absent, falls back cleanly to the best eligible row without looping.
- **`server/tests/agent/test_rental_picker.py`:**
  - Added 4 focused unit/replay tests covering loadout hydration + round-trip + primary preference, prioritized fallback selection (direct bottom-viewport hit + bounded upward scroll + `_scout_live_scene` + `terminal_setup` sync), all-absent / vanished-fallback bounded termination, and Run #24's saved `rental_picker` scenes (`scene-000.jpg`–`scene-009.jpg`) selecting `s_card-3-0069` (`いつまでも続けばいいのに` via `よッたんP`) instead of `0099` with zero `ProduceGuard` violations.
- **`docs/architecture.md`:**
  - Documented optional `rental_support_fallbacks` in the `loadout_*.json` schema.

## Verification

- `server/tests/agent/test_rental_picker.py`: **18 passed**.
- `server/tests/agent/test_produce.py -k rental`: **12 passed** (`30 passed` combined).
- Run #24 saved scenes (`scene-000.jpg`–`scene-009.jpg`) replay with `rental_support_fallbacks = ["s_card-3-0069", "s_card-3-0007", "s_card-3-0025"]`: selects `s_card-3-0069` (`よッたんP`), verifies header, confirms `決定`, syncs `terminal_setup`, zero guard violations.
- `python3 tools/check_policy_tags.py` and `git diff --check`: clean.

## Deploy-Time Config Note

Add the following optional field to `/media/gakumas/data/produce/loadout_agitato.json` at deploy time (runtime data outside git):

```json
"rental_support_fallbacks": ["s_card-3-0069", "s_card-3-0007", "s_card-3-0025"]
```
