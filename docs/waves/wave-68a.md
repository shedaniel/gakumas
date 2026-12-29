# Wave 68A — `wasm32-unknown-unknown` Compatibility, Portable Byte-Slice Loaders & `crates/gk-wasm`

## Goal
Make the shared Rust core (`gk-rules`, `gk-exam`, `gk-produce`, `gk-produce-ui`) runtime-safe on `wasm32-unknown-unknown` with zero native performance regression, add DRY in-memory JSON/byte-slice bundle loaders (delegating disk loaders to them), and create `crates/gk-wasm` (`wasm-bindgen` `GkEngine`) with bit-exact native parity tests.

## Commit SHA
`pending` (branch `t3/wave-68a-wasm-core`)

## Key Changes
1. **Portable `Instant` via `web-time`:**
   - Added `web-time = "1"` to workspace `Cargo.toml`, `crates/gk-exam/Cargo.toml`, and `crates/gk-produce/Cargo.toml`.
   - Replaced `std::time::Instant` with `web_time::Instant` in `crates/gk-exam/src/{endgame.rs,search.rs}` and `crates/gk-produce/src/{sim.rs,loadout_search.rs}` (also covering `early_shop.rs`, `sim/battle_pool.rs`, and `sim/terminal.rs` via `super::*`), eliminating `time not implemented` runtime panics on `wasm32-unknown-unknown` with zero overhead on native targets.
2. **Single-thread `wasm32` worker clamping & sequential fast paths:**
   - Added shared `pub fn clamp_workers(workers: usize) -> usize` in `crates/gk-exam/src/lib.rs` (returns `1` on `wasm32`, `workers.max(1)` on native) and applied it at all worker-count resolution sites across `gk-exam` (`endgame.rs`, `search.rs`) and `gk-produce` (`pick.rs`, `pick/weekly.rs`, `shop_replay.rs`, `sim.rs`, `loadout_search.rs`, `retry.rs`, `sim/terminal.rs`).
   - Added sequential `if workers <= 1` fast paths avoiding `std::thread::scope` / `scope.spawn` at the 3 previously unconditional spawn sites: `crates/gk-produce/src/loadout_search.rs` (`run_jobs`), `crates/gk-produce/src/retry.rs`, and `crates/gk-produce/src/sim/terminal.rs` (`run_batch`).
3. **DRY in-memory JSON / byte-slice bundle loaders:**
   - `crates/gk-exam/src/distill.rs`: `DistillModel::from_bytes(&[u8])` (ZIP magic `PK\x03\x04` dispatch to `from_npz_bytes` / `from_json_bytes`), delegated to by `DistillModel::load`.
   - `crates/gk-rules/src/loader.rs` (+ `lib.rs` exports): `parse_cards_json`, `parse_overrides_json`, `load_card_db_from_json`, `load_cards_from_json`, `parse_items_json`, `parse_drinks_json`, `load_drinks_from_json`, `parse_stage_config_json`, `RuleAliases::from_dbs`, and `RuleAliases::from_json`, with file-based loaders delegating to them.
   - `crates/gk-produce/src/resolve.rs`: `MasterJsonBundle<'a>` + `MasterResolver::from_json_bundle`, delegated to by `MasterResolver::from_dir`.
   - `crates/gk-produce/src/loadout.rs`: `Inventory::from_json(supports, memories)` and `load_saved_loadout_json(json, ...)`, delegated to by `Inventory::load` and `load_saved_loadout`.
   - `crates/gk-produce/src/sim.rs`: `SimEnvJsonBundle<'a>` + `ProduceSimEnv::from_json_bundle`, delegated to by `ProduceSimEnv::load`.
   - `crates/gk-produce/src/formation.rs`: `restore_setup_with_inventory(env, &Inventory, config, json)`, delegated to by `restore_setup`.
4. **New `crates/gk-wasm` crate (`crate-type = ["cdylib", "rlib"]`):**
   - Added `crates/gk-wasm` to workspace `Cargo.toml` with `wasm-bindgen = "0.2"`.
   - Exported `#[wasm_bindgen] pub struct GkEngine` with `new(bundle_json, q_model_npz)`, `version()`, `inspect_screen(scene_json)`, `resolve_ocr_name(kind, text)`, `recommend_exam_turn(request_json)`, `recommend_week(request_json)`, `evaluate_terminal(request_json)`, and `search_loadout_json(request_json)`.
   - Added unit tests in `crates/gk-wasm/src/lib.rs` verifying in-memory bundle + `q_v2.npz` loading and bit-exact parity with native `MasterResolver`, `inspect_produce_screen`, `recommend_week_action`, and `gk_exam::evaluate`.
5. **Docs:**
   - Updated [`docs/setup.md`](../setup.md) (`wasm32-unknown-unknown` target & release build), [`docs/architecture.md`](../architecture.md) (`crates/gk-wasm` workspace entry), [`docs/public-release.md`](../public-release.md), and [`docs/waves/README.md`](README.md).

## Verification Results
- `cargo check --target wasm32-unknown-unknown -p gk-rules -p gk-exam -p gk-produce -p gk-produce-ui -p gk-wasm`: **exit 0** (zero warnings).
- `cargo build --target wasm32-unknown-unknown --release -p gk-wasm`: **exit 0**; `target/wasm32-unknown-unknown/release/gk_wasm.wasm` = **`6,320,061` bytes (`6.1M`) raw**, **`1,700,547` bytes (`1.62 MiB`) gzipped**.
- Native tests (`GK_DATA=/media/gakumas/data`):
  - `gk-rules`: **9 passed, 0 failed** (`2` lib + `7` `load_real_rules`).
  - `gk-exam`: **124 passed, 0 failed, 5 ignored** (`32` lib + `4` `impression_card_mod` + `5` `intra_turn` + `2` `logic_split_bench` + `46` `parity` + `34` `search_tests` + `1` `signature`).
  - `gk-produce-ui`: **192 passed, 0 failed** (`25` lib + `57` `guard_tests` + `85` `screen_tests` + `25` `training_receipt`).
  - `gk-wasm`: **2 passed, 0 failed** (including full real-data `MasterResolver` + `inspect_produce_screen` + `recommend_week_action` + `q_v2.npz` `evaluate` bit-exact parity).
  - `gk-produce`: **223 passed, 8 ignored** (`148` lib in `dev-release` `-O3`, `1` `formation`, `3` `future_deck`, `9` `loadout_tests`, `24` `produce_tests`, `6` `logic_specialty_tests`, `9` `rating_and_sim_tests`, `5` `resolve_tests`, `3` `shop_forecast`, `3` `wave10b_memo`, `4` `wave10c_inner`, `1` `wave10d_schedule` multi-worker determinism, `2` `wave19c_event_change_terminal`, `5` `wave9a_sim`; 3 pre-existing unrelated live-data/golden drift failures: `loadout_tests::live_inventory_recovers_logic_memories_without_false_positives` on updated `$GK_DATA/inventory/memories.json`, and 2 pre-Wave-64C `wave10d_schedule` goldens).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps
- Wire `wasm-pack` / Web Worker harness and `box_v1` codec in the web frontend for **PR1/PR2** (see [`docs/public-release.md`](../public-release.md)).
