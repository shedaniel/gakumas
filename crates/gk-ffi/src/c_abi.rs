//! Isolated C-ABI shim for Android NDK / JNI / UniFFI / ctypes integration.
//!
//! All `unsafe` code in `gk-ffi` is confined exclusively to this thin boundary module.
//! Every entry point:
//! - guards against null pointers fail-closed,
//! - wraps Rust execution in `std::panic::catch_unwind` so panics never unwind across FFI,
//! - returns heap-allocated UTF-8 NUL-terminated JSON strings that the caller frees via
//!   [`gk_string_free`].

#![allow(unsafe_code)]

use std::ffi::{CStr, CString, c_char};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::ptr;

use serde::Serialize;

use crate::{GK_FFI_VERSION, ScannerSession};

/// Opaque handle to a stateful [`ScannerSession`] owned across the C-ABI boundary.
pub struct GkScannerHandle {
    session: ScannerSession,
}

#[derive(Serialize)]
struct FfiErrorEnvelope {
    ok: bool,
    error: String,
}

fn to_c_string(s: String) -> *mut c_char {
    // Strip interior NUL bytes defensively so CString::new never fails.
    let clean = if s.as_bytes().contains(&0) {
        s.replace('\0', "")
    } else {
        s
    };
    CString::new(clean)
        .map(CString::into_raw)
        .unwrap_or(ptr::null_mut())
}

fn error_json(msg: impl Into<String>) -> *mut c_char {
    let payload = serde_json::to_string(&FfiErrorEnvelope {
        ok: false,
        error: msg.into(),
    })
    .unwrap_or_else(|_| r#"{"ok":false,"error":"serialization error"}"#.to_string());
    to_c_string(payload)
}

unsafe fn read_c_str<'a>(ptr: *const c_char) -> Result<&'a str, String> {
    if ptr.is_null() {
        return Err("null pointer passed to gk-ffi".to_string());
    }
    unsafe { CStr::from_ptr(ptr) }
        .to_str()
        .map_err(|e| format!("invalid UTF-8 passed to gk-ffi: {e}"))
}

/// Return the static `gk-ffi` crate version string (caller must free via [`gk_string_free`]).
#[unsafe(no_mangle)]
pub extern "C" fn gk_ffi_version() -> *mut c_char {
    to_c_string(GK_FFI_VERSION.to_string())
}

/// Create a new [`GkScannerHandle`] initialized from `catalogs_json`.
///
/// Returns null if `catalogs_json` is null, invalid UTF-8, or fails masterdata parsing.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn gk_scanner_new(catalogs_json: *const c_char) -> *mut GkScannerHandle {
    let res = catch_unwind(|| {
        let json = unsafe { read_c_str(catalogs_json) }.ok()?;
        let session = ScannerSession::new(json).ok()?;
        Some(Box::into_raw(Box::new(GkScannerHandle { session })))
    });
    res.ok().flatten().unwrap_or(ptr::null_mut())
}

/// Destroy a [`GkScannerHandle`] previously created by [`gk_scanner_new`]. Safe on null.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn gk_scanner_free(handle: *mut GkScannerHandle) {
    if handle.is_null() {
        return;
    }
    let _ = catch_unwind(AssertUnwindSafe(|| {
        drop(unsafe { Box::from_raw(handle) });
    }));
}

/// Reset accumulated supports, memories, and idols on an existing session.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn gk_scanner_reset(handle: *mut GkScannerHandle) {
    if handle.is_null() {
        return;
    }
    let _ = catch_unwind(AssertUnwindSafe(|| {
        let h = unsafe { &mut *handle };
        h.session.reset();
    }));
}

/// Ingest one OCR scene JSON string and return a `ScanProgress` JSON string (or
/// `{"ok":false,"error":"..."}` on failure). Caller must free via [`gk_string_free`].
#[unsafe(no_mangle)]
pub unsafe extern "C" fn gk_scanner_ingest_scene(
    handle: *mut GkScannerHandle,
    ocr_scene_json: *const c_char,
) -> *mut c_char {
    if handle.is_null() {
        return error_json("null scanner handle");
    }
    let res = catch_unwind(AssertUnwindSafe(|| {
        let json = match unsafe { read_c_str(ocr_scene_json) } {
            Ok(s) => s,
            Err(e) => return error_json(e),
        };
        let h = unsafe { &mut *handle };
        match h.session.ingest_scene_json(json) {
            Ok(out) => to_c_string(out),
            Err(e) => error_json(e.to_string()),
        }
    }));
    res.unwrap_or_else(|_| error_json("panic in gk_scanner_ingest_scene"))
}

/// Validate and export canonical minified `box_v1` JSON (or `{"ok":false,"error":"..."}`).
/// Caller must free via [`gk_string_free`].
#[unsafe(no_mangle)]
pub unsafe extern "C" fn gk_scanner_export_box_v1(handle: *const GkScannerHandle) -> *mut c_char {
    if handle.is_null() {
        return error_json("null scanner handle");
    }
    let res = catch_unwind(AssertUnwindSafe(|| {
        let h = unsafe { &*handle };
        match h.session.export_box_v1_json() {
            Ok(out) => to_c_string(out),
            Err(e) => error_json(e.to_string()),
        }
    }));
    res.unwrap_or_else(|_| error_json("panic in gk_scanner_export_box_v1"))
}

/// Free a C string returned by any `gk_*` function. Safe on null.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn gk_string_free(ptr: *mut c_char) {
    if ptr.is_null() {
        return;
    }
    let _ = catch_unwind(AssertUnwindSafe(|| {
        drop(unsafe { CString::from_raw(ptr) });
    }));
}
