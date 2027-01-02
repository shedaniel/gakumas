# Wave 78L-1: `ProduceSimEnv` / Setup Arc Cache & Anchor-Masked `terminal.scout` Static UI Check

## 1. Goal
Ship Workstreams **L1** and **L2** from Research 78L-Prep — zero-score-loss, bit-exact produce latency speedups:
- **L1 (`crates/gk-produce`, `crates/gk-py`):** Eliminate repeated per-call disk reloads of `ProduceSimEnv` and `formation::restore_setup` (`~0.5–1.2 s` per `produce_terminal` call) via bounded process-level `Arc` LRU caches with stat-based `mtime`/size invalidation, and normalize outer `config.deals` in `TerminalSharedCacheKey` so W17 (`deals=32`) reuses `SharedCaches` warmed during W1–W16 (`deals=16`).
- **L2 (`server/gk/agent/terminal.py`):** Replace full-frame `_thumb_diff(pre_thumb, post_thumb) < 1.2` in `_scout()` with an anchor-derived, strictly fail-closed `_ui_regions_static(pre_frame, post_frame, view, report)` check so animated 3D center backgrounds no longer trigger false-positive post-sim `run.scene()` fresh checks and redundant campaign re-plans (`~125–144 s/run` wasted in live runs).

## 2. Commit SHA
Report commit on branch `t3/wave-78l1-env-cache-and-static-ui-check` (local, unpushed).

## 3. Key Changes
- **Portable Rust caching (`crates/gk-produce/src/cache.rs`, `sim.rs`, `loadout.rs`, `formation.rs`, `lib.rs`):**
  - Added single-source `ProduceSimEnv::WATCHED_MASTER_FILES` / `WATCHED_RULES_FILES` / `watched_files()` and `Inventory::WATCHED_FILES` / `watched_files()` so cache fingerprinting and loaders share exact watched file lists.
  - Refactored `formation::restore_setup_with_inventory` around `RestoredSetup` + `resolve_setup[_with_inventory]` + `RestoredSetup::apply` to avoid field drift when caching resolved setups.
  - Added `gk_produce::cache` with lock-free-during-load bounded LRU caches:
    - `load_cached_produce_env` (`Arc<ProduceSimEnv>`, `cap = 4`) keyed by `(master_dir, rules_dir, Vec<FileStamp { exists, len, modified }>)`.
    - `restore_setup_cached` (`Arc<RestoredSetup>`, `cap = 8`) keyed by `(env_key, inventory_dir, inventory_fingerprint, idol, setup_json)`.
    - `terminal_shared_cache_key[_with_fingerprint]` (`cap = 8`) normalizing `config.deals = 0` and hashing watched env file stamps + `GK_DISTILL_PLANS`, while still diverging on `idol`, `plan_weights`, `battle_policy`, `producer_level`, `model_id`, and dirs.
    - `evaluate_terminal_cached` combining all three caches into one portable entry point.
- **Thin PyO3 wiring (`crates/gk-py/src/produce.rs`):**
  - Wired `produce_terminal` → `gk_produce::cache::evaluate_terminal_cached`, and `produce_final_visit` + `farm_validate_policy` → `gk_produce::cache::load_cached_produce_env`, removing duplicate cache/key code from `gk-py`.
- **Anchor-masked static UI check (`server/gk/agent/terminal.py`, `server/tests/agent/test_farm_mode.py`):**
  - Replaced `_frame_thumb` / `_thumb_diff` / `_grab_thumb` in `terminal.py` with `_grab_frame(run)` (releasing raw `pre_frame`/`post_frame` in `finally`) and `_ui_regions_static(pre_frame, post_frame, view, report, *, guard=None)`.
  - Derives every checked rectangle dynamically from `view.elements` (top HUD elements `cy < 0.16`, all `button`/`tile`/`icon`/`badge` elements, and the `report["planned_tap"]` backing box — zero hardcoded coordinates).
  - Strictly fails closed (`return False` → full `run.scene()` fresh verification) on missing/mismatched frames, `view.dialog` present, `guard.classify(view).dangerous`, `< 2` UI anchor boxes, unbacked `planned_tap`, global mean luminance shift `>= 6.0` (dark modal scrim), or any UI/HUD/offer box mean abs BGR diff `>= 1.2`.
  - Updated `server/tests/agent/test_farm_mode.py` (`_grab_thumb` → `_grab_frame`) and `test_scout_fast_static_screen_check_and_fallbacks` (added realistic anchor elements to the static-path mock view).

## 4. Verification & Benchmarks
- **Rust (`-O3` `dev-release`, `GK_DATA=/media/gakumas/data`):**
  - `cargo test --profile dev-release -p gk-produce --lib cache::tests -- --nocapture`: **5 passed, 0 failed** (`Arc::ptr_eq` hit, size & same-size `mtime` invalidation, `RestoredSetup` inventory/setup invalidation, `deals=16` vs `deals=32` `TerminalSharedCacheKey` match + divergence across all other dimensions, and bit-exact cold vs warm `Report` equality).
  - **Rust `-O3` env+setup benchmark:** cold `2,702.42 ms` (`1,999.15 ms` env + `703.27 ms` setup) → warm **`0.121 ms`** (`< 5 ms`, `> 22,000×` faster).
  - `cargo test --profile dev-release -p gk-produce`: **173 passed, 0 failed, 3 ignored** in lib unit tests; **67 passed, 0 failed** across `formation`, `future_deck`, `loadout_tests`, `logic_fixes`, `logic_specialty_tests`, `produce_tests`, `rating_and_sim_tests`, `resolve_tests`, `shop_forecast`, and `wave10b_memo` (note: `wave10c_inner` has 3 pre-existing Wave 60A golden mismatches unrelated to `cache.rs`).
  - `cargo check -p gk-py` & `cargo build --profile dev-release -p gk-py`: clean build, 0 warnings.
- **Python end-to-end (`target/dev-release/libgk_py.so`, `GK_DATA=/media/gakumas/data`):**
  - Baseline uncached release `libgk_py.so` (1-seed `turbofast` `produce_terminal`): `464–1,203 ms` every call (`463–1,182 ms` load overhead).
  - Rebuilt cached `dev-release` `libgk_py.so`: cold `845.89 ms` (`844.52 ms` overhead) → warm median **`26.71 ms`** (`min 15.995 ms` with `-O0` `gk-py` JSON FFI glue; bit-exact identical output).
  - `pytest -q server/tests/agent/test_terminal.py server/tests/agent/test_farm_mode.py`: **86 passed, 0 failed** (including animated 3D center background positive control and all fail-closed negative controls: full & background-only dark modal scrim, HUD P-point digit change, offer tile change, `planned_tap` dim/shift & text-element target & unbacked tap, `view.dialog`, `guard.classify(view).dangerous`, `< 2` anchors, and missing/mismatched frames).
- **Hygiene:** `python3 tools/check_policy_tags.py` (`89 policy IDs match the decision policy`), `git diff --check` clean, `road.py` and `produce.py` untouched.

## 5. Next Steps
- Independent Critic review + merge to `main`, followed by Workstream L3 (`road.py` / `produce.py`) in Wave 78L-2 after Wave 78I lands.
