# Gakumas Companion Scanner (Android — Strictly Read-Only)

Thin Kotlin Android companion app scaffold that passively captures frames via Android `MediaProjection` while the **user manually scrolls** their own Support Card, Memory, and P-Idol screens, feeds on-device OCR text boxes into the shared Rust `crates/gk-ffi` library (`libgk_ffi.so`), and exports a canonical `box_v1` payload directly into the static web optimizer (`site/`) via `#box=v1.<payload>`.

## Safety & Privacy Invariants

Audited directly in [AndroidManifest.xml](app/src/main/AndroidManifest.xml):

| Permission | Declared? | Rationale |
|---|---|---|
| `FOREGROUND_SERVICE` | Yes | Required to run the read-only `MediaProjection` capture service |
| `FOREGROUND_SERVICE_MEDIA_PROJECTION` | Yes | Android 14+ foreground service type for read-only screen capture |
| `POST_NOTIFICATIONS` | Yes | Displays the ongoing read-only scan notification |
| `BIND_ACCESSIBILITY_SERVICE` | **NO** | Never declared; zero automated game input |
| `INJECT_EVENTS` / `WRITE_SECURE_SETTINGS` | **NO** | Never declared; zero input injection |
| `INTERNET` | **NO** | 100% offline; opens the user's browser via `Intent.ACTION_VIEW` with `#box=v1.<payload>` in the URL fragment |

## Architecture

- **`crates/gk-ffi`** (shared Rust core): wraps `gk-produce-ui` (screen classification + OCR normalization) and `gk-produce` (`MasterResolver::from_json_bundle` + `box_v1::BoxV1` deduplication & fail-closed validation).
- **`NativeScannerBridge.kt`**: thin Kotlin JNI/C-ABI bridge to `libgk_ffi.so`.
- **`ScreenCaptureService.kt`**: read-only `MediaProjection` + `VirtualDisplay` + `ImageReader` throttled to ~1.5 FPS (`650 ms`) with a coarse luma-diff stillness gate to skip scrolling frames.
- **`BoxV1Exporter.kt`**: pure Kotlin `Deflater(BEST_COMPRESSION, nowrap=true)` (raw DEFLATE L9) + `Base64.URL_SAFE | NO_PADDING | NO_WRAP` encoder producing `#box=v1.<payload>` matching `tools/box_v1.py` and `site/src/lib/boxV1.ts` byte-for-byte, plus `Intent.ACTION_VIEW` browser handoff.
- **`MainActivity.kt`**: minimal Compose UI with Start/Stop Scan, live Supports/Memories/Idols counters, **Open in Optimizer**, **Copy `#box=v1` Link**, and **Export `.json`** (zero manual card/ability ticking UI).

## Building with Rust NDK + Gradle

### Prerequisites

- Android SDK (API 35) + Android NDK (r27+) with `ANDROID_NDK_HOME` set
- JDK 17+ and Gradle 8.10+ (or Android Studio Ladybug+)
- Rust targets & `cargo-ndk`:
  ```bash
  rustup target add aarch64-linux-android armv7-linux-androideabi x86_64-linux-android
  cargo install cargo-ndk
  ```

### 1. Build `libgk_ffi.so` (with JNI bridge) from the workspace root

```bash
cargo ndk \
  -t arm64-v8a \
  -t armeabi-v7a \
  -t x86_64 \
  -o android/app/src/main/jniLibs \
  build --release -p gk-ffi --features jni
```

### 2. Bundle pinned masterdata catalogs (optional for offline snapping)

Place a combined `master_catalogs.json` (keys: `cards`, `items`, `drinks`, `legend`, `supports`, `memories`, `master_rev`) in `android/app/src/main/assets/master_catalogs.json`.

### 3. Build the Android APK

```bash
cd android
gradle :app:assembleDebug
# or open `android/` in Android Studio and build `:app`
```
