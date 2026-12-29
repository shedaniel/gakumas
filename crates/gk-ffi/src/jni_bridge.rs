//! Optional JNI bridge for Android (`dev.gakumas.scanner.NativeScannerBridge`).
//!
//! All `unsafe` code for JNI interop is confined to this module (enabled behind the
//! optional `jni` Cargo feature so core `lib.rs` and `parser.rs` remain `#![deny(unsafe_code)]`).
//! Every exported entry point:
//! - matches the exact `@JvmStatic external fun` declarations in `NativeScannerBridge.kt`,
//! - guards against null strings and `0` handles fail-closed,
//! - wraps Rust execution in `std::panic::catch_unwind` so panics never unwind across JNI,
//! - delegates directly to [`ScannerSession`] with zero duplicated parsing or validation logic.

#![allow(unsafe_code)]

use std::panic::{AssertUnwindSafe, catch_unwind};
use std::ptr;

use jni::JNIEnv;
use jni::objects::{JClass, JString};
use jni::sys::{jlong, jstring};

use crate::{GK_FFI_VERSION, ScannerSession, ffi_error_json};

fn to_jstring(env: &JNIEnv<'_>, s: &str) -> jstring {
    env.new_string(s)
        .map(JString::into_raw)
        .unwrap_or(ptr::null_mut())
}

fn read_jstring(env: &mut JNIEnv<'_>, input: &JString<'_>) -> Result<String, String> {
    if input.is_null() {
        return Err("null string passed to gk-ffi JNI".to_string());
    }
    env.get_string(input)
        .map(|s| s.to_string_lossy().into_owned())
        .map_err(|e| format!("failed to read JNI string: {e}"))
}

/// `NativeScannerBridge.nativeVersion(): String`
#[unsafe(no_mangle)]
pub extern "system" fn Java_dev_gakumas_scanner_NativeScannerBridge_nativeVersion<'local>(
    env: JNIEnv<'local>,
    _class: JClass<'local>,
) -> jstring {
    catch_unwind(AssertUnwindSafe(|| to_jstring(&env, GK_FFI_VERSION)))
        .unwrap_or(ptr::null_mut())
}

/// `NativeScannerBridge.nativeCreateSession(catalogsJson: String): Long`
///
/// Returns `0` on null input, invalid JSON, masterdata error, or panic.
#[unsafe(no_mangle)]
pub extern "system" fn Java_dev_gakumas_scanner_NativeScannerBridge_nativeCreateSession<'local>(
    mut env: JNIEnv<'local>,
    _class: JClass<'local>,
    catalogs_json: JString<'local>,
) -> jlong {
    let res = catch_unwind(AssertUnwindSafe(|| {
        let json = read_jstring(&mut env, &catalogs_json).ok()?;
        let session = ScannerSession::new(&json).ok()?;
        Some(Box::into_raw(Box::new(session)) as usize as jlong)
    }));
    res.ok().flatten().unwrap_or(0)
}

/// `NativeScannerBridge.nativeDestroySession(handle: Long)` — safe on `0`.
#[unsafe(no_mangle)]
pub unsafe extern "system" fn Java_dev_gakumas_scanner_NativeScannerBridge_nativeDestroySession<
    'local,
>(
    _env: JNIEnv<'local>,
    _class: JClass<'local>,
    handle: jlong,
) {
    if handle == 0 {
        return;
    }
    let _ = catch_unwind(AssertUnwindSafe(|| {
        let ptr = handle as usize as *mut ScannerSession;
        drop(unsafe { Box::from_raw(ptr) });
    }));
}

/// `NativeScannerBridge.nativeReset(handle: Long)` — safe on `0`.
#[unsafe(no_mangle)]
pub unsafe extern "system" fn Java_dev_gakumas_scanner_NativeScannerBridge_nativeReset<'local>(
    _env: JNIEnv<'local>,
    _class: JClass<'local>,
    handle: jlong,
) {
    if handle == 0 {
        return;
    }
    let _ = catch_unwind(AssertUnwindSafe(|| {
        let session = unsafe { &mut *(handle as usize as *mut ScannerSession) };
        session.reset();
    }));
}

/// `NativeScannerBridge.nativeIngestScene(handle: Long, ocrSceneJson: String): String`
///
/// Returns `ScanProgress` JSON or `{"ok":false,"error":"..."}` on failure.
#[unsafe(no_mangle)]
pub unsafe extern "system" fn Java_dev_gakumas_scanner_NativeScannerBridge_nativeIngestScene<
    'local,
>(
    mut env: JNIEnv<'local>,
    _class: JClass<'local>,
    handle: jlong,
    ocr_scene_json: JString<'local>,
) -> jstring {
    if handle == 0 {
        return to_jstring(&env, &ffi_error_json("null scanner handle"));
    }
    let payload = catch_unwind(AssertUnwindSafe(|| {
        let json = match read_jstring(&mut env, &ocr_scene_json) {
            Ok(s) => s,
            Err(e) => return ffi_error_json(e),
        };
        let session = unsafe { &mut *(handle as usize as *mut ScannerSession) };
        match session.ingest_scene_json(&json) {
            Ok(out) => out,
            Err(e) => ffi_error_json(e.to_string()),
        }
    }))
    .unwrap_or_else(|_| ffi_error_json("panic in nativeIngestScene"));
    to_jstring(&env, &payload)
}

/// `NativeScannerBridge.nativeExportBoxV1(handle: Long): String`
///
/// Returns canonical minified `box_v1` JSON or `{"ok":false,"error":"..."}` on failure.
#[unsafe(no_mangle)]
pub unsafe extern "system" fn Java_dev_gakumas_scanner_NativeScannerBridge_nativeExportBoxV1<
    'local,
>(
    env: JNIEnv<'local>,
    _class: JClass<'local>,
    handle: jlong,
) -> jstring {
    if handle == 0 {
        return to_jstring(&env, &ffi_error_json("null scanner handle"));
    }
    let payload = catch_unwind(AssertUnwindSafe(|| {
        let session = unsafe { &*(handle as usize as *const ScannerSession) };
        match session.export_box_v1_json() {
            Ok(out) => out,
            Err(e) => ffi_error_json(e.to_string()),
        }
    }))
    .unwrap_or_else(|_| ffi_error_json("panic in nativeExportBoxV1"));
    to_jstring(&env, &payload)
}
