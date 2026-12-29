# Wave 68B-1 — Shared Rust `box_v1` Codec & Offline CRN Computed Wiki Generator

## 1. Goal

Build the Public Release PR2 foundation in an isolated worktree without duplicating any game rules or inventory logic:
1. Implement the shared, `wasm32-unknown-unknown`-clean `box_v1` codec in `crates/gk-produce/src/box_v1.rs` and wire `validate_box_v1` / `search_loadout_box_v1` into `crates/gk-wasm/src/lib.rs`.
2. Add the stdlib-only `tools/box_v1.py` wire codec CLI (`#box=v1.<base64url(deflate-raw(json))>`) and `tools/build_computed_wiki.py` offline CRN Computed Wiki static JSON generator invoking the compiled release Rust `produce_sim` binary.

## 2. Commit SHA

- Branch: `t3/wave-68b1-box-v1-and-wiki-gen` (committed locally, not pushed).

## 3. Key Changes

- **Shared Rust `box_v1` codec (`crates/gk-produce/src/box_v1.rs`, re-exported from `crates/gk-produce/src/lib.rs`):**
  - Implements the `docs/public-release.md` §3 `box_v1` JSON schema (`schema: "box_v1"` / numeric `v: 1`, `exported_at`, `master_rev`, `idols` `[id, lb, training_lv?]`, `supports` `[id, lv, lb]`, `memories` `{i, p, s, a, c, t, ph, r, idx}`, `friend_rentals`).
  - Pure Rust, `wasm32-unknown-unknown`-clean, zero `unsafe`, fail-closed validation (`BoxV1::validate`, `BoxV1::validate_against_catalogs` emitting non-fatal warnings for unknown future masterdata IDs while rejecting unsupported versions, out-of-bounds levels/LBs/stats, and malformed IDs).
  - Lossless bidirectional conversion: `BoxV1::from_inventory(&Inventory)` (deduplicating supports by highest `(lb, lv)` and memories by canonical key) and `BoxV1::to_inventory() -> Result<Inventory, String>`.
- **WASM bindings (`crates/gk-wasm/src/lib.rs`):**
  - Extracted shared private `GkEngine::search_loadout_with_inventory()` reused DRYly by both `search_loadout_json_inner` and `search_loadout_box_v1_inner`.
  - Exposed `GkEngine::validate_box_v1(box_v1_json)` and `GkEngine::search_loadout_box_v1(box_v1_json, request_json)` via `#[wasm_bindgen]`.
- **Wire codec & offline CRN Computed Wiki generator (`tools/box_v1.py`, `tools/build_computed_wiki.py`):**
  - `tools/box_v1.py`: pure-stdlib `deflate-raw` (L9) + `base64url` (no padding) `#box=v1.<payload>` encoder/decoder and desktop inventory exporter (`encode`, `decode`, `export-inventory`) with fail-closed validation matching Rust `box_v1.rs`.
  - `tools/build_computed_wiki.py`: CLI (`--data-dir`, `--rules-dir`, `--out-dir`, `--seeds`, `--seed`, `--quick`, `--workers`, `--max-supports`, `--produce-sim`, `--model`) invoking release `produce_sim --dump` under matched CRN seeds (zero re-implemented game logic) to emit `manifest.json`, `supports.json` (per-plan paired CRN `ΔEval ± SE`, `mean_eval`, `p90_eval`, `pass_rate`, and LB0 vs LB4 scaling curve), `cards.json` (offer-pool cards + `特別指導` custom metadata + sim pick/eval ratings), `drinks.json`, and `idols.json`.
- **Tests & Docs:**
  - Added unit tests in `crates/gk-produce/src/box_v1.rs`, `crates/gk-wasm/src/lib.rs`, and `server/tests/test_box_v1_and_wiki.py`.
  - Documented `GkEngine::{validate_box_v1,search_loadout_box_v1}`, `tools/box_v1.py`, and `tools/build_computed_wiki.py` CLI usage in `docs/public-release.md`.

## 4. Verification / Smoke Results

- `cargo check --target wasm32-unknown-unknown -p gk-produce -p gk-wasm`: exit 0, zero warnings.
- `GK_DATA=/media/gakumas/data cargo test -p gk-produce --lib box_v1`: 4 passed, 0 failed (including real `$GK_DATA/inventory` round-trip + negative fail-closed tests).
- `GK_DATA=/media/gakumas/data cargo test -p gk-wasm`: 3 passed, 0 failed, 1 ignored (`validate_box_v1_and_search_guards`, `reject_unknown_catalog_kind`, `engine_loads_from_real_slices_and_matches_native_parity`; `search_loadout_box_v1_end_to_end` marked `#[ignore]` for debug `-O0` speed).
- `uv run --with pytest pytest server/tests/test_box_v1_and_wiki.py -v`: 5 passed, 0 failed.
- `python3 tools/build_computed_wiki.py --quick --out-dir /tmp/wiki_smoke`: exit 0, generated `manifest.json` (577 B), `supports.json` (9.0 KB, 6 supports across 3 plans + LB0 vs LB4 curves), `cards.json` (195 KB, 174 cards), `drinks.json` (22 KB, 29 drinks), `idols.json` (236 KB, 167 idols).
- `python3 tools/check_policy_tags.py`: passed (`81 policy IDs match the decision policy`).
- `git diff --check`: clean.

## 5. Next Steps

- Run a full `--seeds 32` offline CRN sweep to publish the PR2 static Computed Wiki datasets.
- Wire the PR2 static Computed Wiki frontend and PR3 browser Web Worker `GkEngine::search_loadout_box_v1` consumer.
