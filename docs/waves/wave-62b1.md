# Wave 62B-1 — Target `rental_support` selection & `terminal_setup` sync in `rental_picker`

## Goal
Fix `rental_picker` in `server/gk/agent/produce.py` so it selects the target `rental_support` configured in the active loadout (e.g. `loadout_agitato.json` → `s_card-3-0093` `長旅おつかれさま！`, Lv60 LB4) instead of blindly tapping `card_candidates[0]` (`s_card-3-0099` `もうすぐ本番ですね`), and keeps `state.terminal_setup["rental_support"]` synced with the actual verified rental.

## Commit SHA
`pending` (local branch `t3/wave-62b1-rental-picker-target`, not pushed)

## Key Changes
- **Masterdata-backed target resolution (zero hardcoded card names):**
  - Added cached `_support_master_tables()`, `_resolve_support_record()`, `_build_rental_setup_entry()`, and `_fold_support_name()` in `server/gk/agent/produce.py` reading `$GK_DATA/master/supports.json` (plus `resolve.resolve("support", ...)` fallback) to map support IDs/names to their canonical metadata and `ProduceReward` item/card names (e.g. `s_card-3-0093` ↔ `夢を叶えるために`, `s_card-3-0099` ↔ `素敵なお仕事`).
  - Hydrated `ProduceState.setup_rental_target` from `loadout_raw.get("rental_support")` in `_hydrate_state_from_loadout()`, and persisted `setup_rental_target`, `setup_rental_actual`, and `setup_rental_verified` in `ProduceState.to_dict()` / `from_dict()`.
- **Live-frame `rental_picker` matching, bounded scroll & fallback sync:**
  - Reused `slot20.support_header_name()` (`_rental_header_info()`) to verify the currently selected support card in the header (`y ≈ 0.12` above `獲得`) and grouped friend rows via `_extract_rental_rows()` (capturing each row's safe tap anchor, `x ≈ 0.365` reward `tile`, and parsed `Lv`/LB).
  - Direct-matches visible rows by reward tile or text (preferring highest `level` / `limit_break`), skips rows whose detected reward tile contradicts the target, probes uncontradicted rows when reward tiles are absent, and scrolls down using anchor-derived `_rental_list_swipe()` (reusing `slot20.list_band()` & `slot20.picker_footer_buttons()`, bounded by `RENTAL_PICKER_MAX_SCROLLS = 10`, stopping on unchanged viewport).
  - Wired `scroll_rental_picker` into `_scout_live_scene()`, `_MODERATE_SETTLE_ACTIONS`, and the loop-detector disambiguator so repeated downward scrolls never trigger false action-loop stops or `_anchored_tap` rejection.
  - When the target rental is absent from the entire friend list, logs a `WARNING`, falls back to the best available rental, and syncs `state.terminal_setup["rental_support"]` (both immediately and on `start_produce`) to the actual resolved `InvSupport` dict (or `None` when unresolvable so Rust `_normalize_setup()` omits it cleanly rather than lying to `gk-produce`).
  - Preserved legacy first-eligible-row behavior when `rental_support` is not configured.
- **Docs & Tests:**
  - Added `server/tests/agent/test_rental_picker.py` (7 unit tests covering index-2 selection, highest Lv/LB tie-break, below-fold anchor-derived scrolling + `_scout_live_scene`, absent-target fallback + `terminal_setup` sync, unresolved fallback clearing stale `terminal_setup`, row probing without tiles + `ProduceGuard` allow check, legacy behavior, and state round-trip).
  - Updated `POLICY[DESKTOP-08]` in `docs/decision-policy.md`.

## Verification
- Live saved-frame replay on `/media/gakumas/data/produce/evidence/20261228-162747-初-legend-葛城リーリヤ_Agitato_/events.jsonl` line 189 (`scene-078.png`): detects `header_rental_name='もうすぐ本番ですね'` (`header_matches_target=False`), sees both visible rows (`ひびの`, `りう`) carry `素敵なお仕事` (`!= 夢を叶えるために`), and immediately plans `scroll_rental_picker` `[0.5009, 0.7032] → [0.5009, 0.5072]`.
- `pytest -q server/tests/agent/test_rental_picker.py server/tests/agent/test_produce.py -k "rental"` — `19 passed`.
- `python3 tools/check_policy_tags.py` — `81 policy IDs match the decision policy`.
- `git diff --check` — clean.

## Next Steps
- Run independent Critic review and merge/push to `origin/main` before the next live Agitato run to verify `s_card-3-0093` (`長旅おつかれさま！`) is selected live.
