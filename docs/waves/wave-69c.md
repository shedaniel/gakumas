# Wave 69C — Public Release PR2/PR3/PR4 Integration & Critic Follow-Ups

## Goal

Close the remaining integration and Critic follow-up gaps from Waves 68B-1, 68B-2, and 68C:
1. Add the optional `jni` feature + panic-safe, null-safe JNI bridge (`crates/gk-ffi/src/jni_bridge.rs`) matching `NativeScannerBridge.kt`, make `infer_lb_from_cap` rarity-aware (`SSR`/`SR`/`R`), and tighten `dedupe_supports` visibility in `crates/gk-produce/src/box_v1.rs`.
2. Fix the two Critic nits in `tools/build_computed_wiki.py` (check `CARGO_TARGET_DIR` first, drop unused `lb0_cap`), add stdlib-only `tools/export_wasm_bundle.py`, and wire it into `site/scripts/build_wasm.sh`.

## Commit SHA

`pending` (local commit on branch `t3/wave-69c-public-release-integration`)

## Key Changes

- **`crates/gk-ffi/Cargo.toml`, `crates/gk-ffi/src/lib.rs`, `crates/gk-ffi/src/c_abi.rs`, `crates/gk-ffi/src/jni_bridge.rs`**:
  - Added optional `jni = { version = "0.21", optional = true }` behind Cargo feature `jni` while keeping `#![deny(unsafe_code)]` across core `lib.rs` and `parser.rs`.
  - Implemented `jni_bridge.rs` exporting all 6 `@JvmStatic external fun` entry points declared in `android/app/src/main/kotlin/dev/gakumas/scanner/NativeScannerBridge.kt` (`nativeVersion`, `nativeCreateSession`, `nativeDestroySession`, `nativeReset`, `nativeIngestScene`, `nativeExportBoxV1`) with `catch_unwind` panic safety, null-string / zero-handle fail-closed guards, and shared DRY `crate::ffi_error_json()` reused by both `c_abi.rs` and `jni_bridge.rs`.
- **`crates/gk-ffi/src/parser.rs`, `crates/gk-ffi/src/lib.rs`**:
  - Updated `infer_lb_from_cap(cap: u32, rarity: Option<&str>)` to use the resolved support card's rarity (`SSR` `40..=60`, `SR` `30..=50`, `R` `20..=40`, step 5; unknown rarity fails closed to `None`) and added unit + end-to-end `ScannerSession` tests covering SSR/SR/R cap inference.
- **`crates/gk-produce/src/box_v1.rs`**:
  - Tightened `dedupe_supports` visibility from `pub fn` to private `fn` (confirmed zero external callers).
- **`tools/build_computed_wiki.py`**:
  - Checked `CARGO_TARGET_DIR` before falling back to repo/project target paths in `find_produce_sim()`.
  - Removed unused `lb0_cap = int(caps[0])` in the LB4 sweep loop.
- **`tools/export_wasm_bundle.py`, `site/scripts/build_wasm.sh`, `crates/gk-wasm/src/lib.rs`**:
  - Added stdlib-only `tools/export_wasm_bundle.py` packaging `$GK_DATA/master/*.json` + `server/gk/exam/rules/*.json` into the exact `BundleJson` schema (`bundle.json`) plus copying `q_v2.npz`.
  - Wired `tools/export_wasm_bundle.py` into `site/scripts/build_wasm.sh` (skippable via `SKIP_WASM_BUNDLE=1`) for one-command WASM + masterdata bundle builds.
  - Added `engine_loads_exported_wasm_bundle_dir_when_set` in `crates/gk-wasm/src/lib.rs` and unit tests in `server/tests/test_box_v1_and_wiki.py`.
- **Docs**: Updated `docs/public-release.md`, `android/README.md`, `docs/waves/wave-69c.md`, and `docs/waves/README.md`.

## Verification / CRN Results

- `python3 tools/export_wasm_bundle.py --data-dir /media/gakumas/data --out-dir /tmp/wasm_bundle_smoke`:
  - `bundle.json`: `8,124,936 B` (`7.75 MiB` raw, `375,340 B` / `0.36 MiB` gzip, 11 keys)
  - `q_v2.npz`: `325,917 B` (`318.3 KiB`)
- `GK_DATA=/media/gakumas/data cargo test -p gk-ffi`: `6 passed; 0 failed`
- `cargo check -p gk-ffi --features jni`: passed, `0` warnings
- `GK_WASM_BUNDLE_DIR=/tmp/wasm_bundle_smoke cargo test -p gk-wasm`: `4 passed; 0 failed; 1 ignored` (`engine_loads_exported_wasm_bundle_dir_when_set` ok)
- `cargo check --target wasm32-unknown-unknown -p gk-produce -p gk-wasm`: passed, `0` warnings
- `cargo check --workspace --exclude gk-py`: passed, `0` warnings
- `uv run --no-project --python /home/shedaniel/.t3/projects/gakumas/server/.venv/bin/python --with pytest pytest server/tests/test_box_v1_and_wiki.py -q`: `7 passed`
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
- `git diff --check`: clean

## Next Steps

- Build `libgk_ffi.so` with `cargo ndk ... build --release -p gk-ffi --features jni` and exercise end-to-end Android instrumentation tests on a device/emulator.
- Wire CI/release workflow to run `bash site/scripts/build_wasm.sh` + `tools/build_computed_wiki.py` and publish `site/dist/`.
