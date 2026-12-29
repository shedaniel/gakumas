# Wave 68C — Shared Rust `gk-ffi` Companion Scanner Core & Read-Only Android Scaffold

## Goal

Build the PR4 foundation (`docs/public-release.md` §5.3): a portable, zero-`unsafe`-core Rust companion scanner library (`crates/gk-ffi`) wrapping `gk-produce-ui` and `gk-produce::box_v1`, paired with a strictly read-only, non-interactive Android `MediaProjection` companion scanner scaffold under `android/`.

## Commit SHA

`pending` (branch `t3/wave-68c-ffi-and-android-scanner`)

## Key Changes

1. **Shared Rust Companion Scanner Core (`crates/gk-ffi`, added to workspace `Cargo.toml`):**
   - `crate-type = ["cdylib", "staticlib", "rlib"]` with `#![deny(unsafe_code)]` across core logic and an isolated, null-safe, `catch_unwind`-guarded C-ABI boundary (`crates/gk-ffi/src/c_abi.rs`).
   - Reused `gk_produce::MasterResolver::from_json_bundle`, `gk_produce::box_v1::{BoxV1, memory_dedupe_key, dedupe_supports}` (promoted `pub` in `crates/gk-produce/src/box_v1.rs` for zero DRY duplication), and `gk_produce_ui::{inspect_produce_screen, SceneItem, clean_text, norm_scene_text}`.
   - Implemented stateful `ScannerSession` (`new`, `from_bundle`, `ingest_scene`, `ingest_scene_json`, `export_box_v1`, `export_box_v1_json`, `progress`, `reset`, `set_exported_at`, `set_master_rev`) and anchor-relative OCR parser (`crates/gk-ffi/src/parser.rs`, zero hardcoded pixel coordinates) handling Support Card, Memory, and P-Idol passive scanning, highest-`(lb, lv)` deduplication, and fail-closed `BoxV1::validate()` export.
2. **Strictly Read-Only Android Companion Scanner Scaffold (`android/`):**
   - Clean Kotlin + Gradle + Jetpack Compose project (`android/settings.gradle.kts`, `android/build.gradle.kts`, `android/gradle.properties`, `android/app/build.gradle.kts`, `android/README.md`).
   - `AndroidManifest.xml` declares **only** `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_MEDIA_PROJECTION`, and `POST_NOTIFICATIONS` — **zero** `BIND_ACCESSIBILITY_SERVICE`, **zero** input-injection permissions (`INJECT_EVENTS`, `WRITE_SECURE_SETTINGS`), and **zero** `INTERNET` permission.
   - `ScreenCaptureService.kt`: read-only `MediaProjection` + `VirtualDisplay` + `ImageReader` frame grabber throttled to ~1.5 FPS (`650 ms`) with a coarse luma-diff stillness gate.
   - `BoxV1Exporter.kt`: pure Kotlin `Deflater(BEST_COMPRESSION, nowrap=true)` + `Base64.URL_SAFE | NO_PADDING | NO_WRAP` encoder producing `#box=v1.<payload>` matching `tools/box_v1.py` & `site/src/lib/boxV1.ts` byte-for-byte, plus `Intent.ACTION_VIEW` zero-network browser handoff.
   - `NativeScannerBridge.kt`: clean `ScannerBridge` interface + JNI bridge to `libgk_ffi.so`.
   - `MainActivity.kt`: minimal Start/Stop Scan UI with live Supports / Memories / Idols counters and **Open in Optimizer** / **Copy `#box=v1` Link** / **Export `.json`** actions (zero manual card/ability ticking UI).
3. **Documentation:**
   - Updated `docs/public-release.md` (§5.3), `docs/architecture.md`, and `docs/waves/README.md`.

## Verification

- `GK_DATA=/media/gakumas/data cargo test -p gk-ffi`: **5 passed, 0 failed** (synthetic support/memory/idol ingestion & dedup, fail-closed negative & non-inventory screen guards, C-ABI roundtrip & null-safety, and real `$GK_DATA/master` roundtrip validated via `BoxV1::validate_against_catalogs`).
- `cargo check --workspace --exclude gk-py`: green with zero warnings across all workspace crates (`gk-rules`, `gk-exam`, `gk-produce`, `gk-produce-ui`, `gk-wasm`, `gk-ffi`).
- `python3 tools/check_policy_tags.py`: passed.
- `git diff --check`: clean.
- Android manifest permission audit: verified only `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_MEDIA_PROJECTION`, and `POST_NOTIFICATIONS` are declared (0 accessibility, 0 input injection, 0 `INTERNET`).

## Next Steps

- Wire an on-device Japanese OCR recognizer (ML Kit Japanese Text Recognition or PP-OCRv5 mobile ONNX) into `ScreenCaptureService.frameConsumer` and add JNI/UniFFI glue + Android instrumentation tests against real scrolled screen captures for PR4 exit criteria (≥98% masterdata snap accuracy).
