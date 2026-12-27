# Wave 58E — Pure-Python Zero-Score-Loss Produce UX & Speed Improvements

## Goal

Eliminate three pure-Python produce setup and weekly-loop latency/UX bottlenecks with zero Rust changes, zero score loss, and zero hardcoded idol/card names or pixel coordinates:

1. **Smart `step1_idol` carousel direction** (`server/gk/agent/produce.py`): persist observed `(idol_id -> carousel_index)` order dynamically in `$GK_DATA/produce/idol_carousel_order.json` and step in the shorter direction when both current and target idols are cached.
2. **Skip redundant terminal MC eval on forced 1-choice `week_schedule` steps** (`server/gk/agent/produce.py`): bypass the 10–17s Rust terminal MC simulation when only 1 legal selectable schedule option exists.
3. **Resolve matching per-idol loadout when `loadout="auto"`** (`server/gk/agent/produce.py`): scan `$GK_DATA/produce/loadout*.json` (excluding `*.bak.json`) for the newest valid loadout matching the requested idol's `idol` / `idol_id`, falling back to `loadout.json` only when no per-idol file matches or no idol is specified.

## Commit SHA

- See `git log -1` (committed locally on `t3/produce-ux-speed-improvements`; not pushed).

## Key Changes

1. **`step1_idol` dynamic carousel order cache (`server/gk/agent/produce.py`)**
   - Added `_load_idol_carousel_order()` and `_save_idol_carousel_order()` persisting normalized `(idol_id -> carousel_index)` maps atomically to `$GK_DATA/produce/idol_carousel_order.json` (strictly read-only fallback if absent, corrupt, or unwritable; never fails).
   - Tracked runtime-only `setup_idol_trail`, `setup_idol_pos`, and `setup_idol_last_id` on `ProduceState`, merging newly observed carousel transitions into the cache during live runs (`not st.dry_run`).
   - Updated `_step1_idol_initial_dir()` to pick `"prev"` if `target_pos < cur_pos` else `"next"` when both the current card and exact requested card are cached, falling back to the existing rarity-rank heuristic and full bidirectional boundary-reversal sweep if uncached or stale. Exact idol ID verification before tapping `次へ` is preserved unchanged.
2. **Forced 1-choice `week_schedule` terminal MC skip (`server/gk/agent/produce.py`)**
   - In the `week_schedule` terminal branch, after `growth.incomplete_schedule_hud(v, st, ws)` passes and `options` is filtered to legal selectable actions, when `len(options) == 1` validates the option via `terminal._activity_choice(sole)`, builds the `WeekRecommendation` directly, and records `result["parsed"]["terminal"] = {"skipped": True, "reason": "sole_legal_option", ...}` without invoking `terminal.activity()`. Multi-choice weeks (`len(options) >= 2`) continue calling `terminal.activity()` unchanged.
3. **Per-idol `loadout="auto"` resolution (`server/gk/agent/produce.py`)**
   - Added `_loadout_matches_idol()` and updated `_loadout_path(arg, data_dir, *, idol="")` and `_load_loadout_data(..., idol="")` so `loadout="auto"` scans `$GK_DATA/produce/loadout*.json`, skips `*.bak.json` and malformed JSON, matches by `idol_id` or `idol` (zero hardcoded names/filenames), and selects the newest matching file by `(mtime_ns, name != "loadout.json", name)` before falling back to `loadout.json`.
   - Forwarded `idol=state.idol` from `_hydrate_state_from_loadout()`, `_slot20_hook()`, and `start_produce` `terminal_setup` loading.
4. **Unit tests (`server/tests/agent/test_wave58e_ux_speed.py`)**
   - Added 6 self-contained tests covering carousel cache shortest-direction selection, persistence, corrupt/unwritable fallback, stale-cache reversal and self-healing update, forced 1-choice MC skip + HUD guard + 2-choice MC call, and `loadout="auto"` newest non-`.bak` per-idol resolution.

## Verification

- `test_wave58e_ux_speed.py`: `6 passed`
- `test_slot20.py`: `62 passed`
- `test_produce.py -k "step1_idol or loadout"`: `13 passed`
- `test_terminal.py -k "activity or week_schedule"`: `4 passed`
- Read-only check against `/media/gakumas/data/produce`: `loadout="auto"` resolves `Agitato` → `loadout_agitato.json`, `白線` → `loadout_hakusen.json`, `The Rolling Riceball` → `loadout_ume_riceball.json`, excluding all `*.bak.json` files and stale Dec 12 `loadout.json`.
- `python3 tools/check_policy_tags.py`: passed
- `git diff --check`: clean

## Next Steps

- On the next live run, `step1_idol` will automatically populate `$GK_DATA/produce/idol_carousel_order.json` and immediately shorten subsequent same-rarity SSR switches.
