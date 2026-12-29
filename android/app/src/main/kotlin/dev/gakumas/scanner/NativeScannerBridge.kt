package dev.gakumas.scanner

import org.json.JSONObject

/**
 * Live scanner progress snapshot deserialized from `gk-ffi`'s `ScanProgress` JSON.
 */
data class ScanProgress(
    val supportsCount: Int = 0,
    val memoriesCount: Int = 0,
    val idolsCount: Int = 0,
    val screenKind: String = "idle",
    val produceScreenKind: String = "unknown",
    val newlyAddedTotal: Int = 0,
    val updated: Int = 0,
    val framesIngested: Long = 0,
) {
    companion object {
        fun fromJson(json: String): ScanProgress {
            val obj = JSONObject(json)
            if (obj.has("ok") && !obj.optBoolean("ok", true)) {
                throw IllegalStateException(obj.optString("error", "gk-ffi error"))
            }
            val newlyAdded = obj.optJSONObject("newly_added")
            return ScanProgress(
                supportsCount = obj.optInt("supports_count", 0),
                memoriesCount = obj.optInt("memories_count", 0),
                idolsCount = obj.optInt("idols_count", 0),
                screenKind = obj.optString("screen_kind", "unknown"),
                produceScreenKind = obj.optString("produce_screen_kind", "unknown"),
                newlyAddedTotal = newlyAdded?.optInt("total", 0) ?: 0,
                updated = obj.optInt("updated", 0),
                framesIngested = obj.optLong("frames_ingested", 0L),
            )
        }
    }
}

/**
 * Clean abstraction over the Rust `crates/gk-ffi` `ScannerSession` core.
 *
 * Allows unit tests to supply a pure-Kotlin fake while production builds load
 * `libgk_ffi.so` compiled from `crates/gk-ffi` via `cargo ndk`.
 */
interface ScannerBridge : AutoCloseable {
    fun ingestScene(ocrSceneJson: String): ScanProgress
    fun exportBoxV1Json(): String
    fun reset()
    fun version(): String
}

/**
 * JNI bridge to the shared Rust `libgk_ffi.so` library (`crates/gk-ffi`).
 *
 * Exposes read-only screen classification, masterdata name snapping, deduplication,
 * and canonical `box_v1` export. Contains zero game-input primitives.
 */
class NativeScannerBridge private constructor(
    private var nativeHandle: Long,
) : ScannerBridge {

    init {
        require(nativeHandle != 0L) { "Failed to initialize native gk-ffi ScannerSession" }
    }

    @Synchronized
    override fun ingestScene(ocrSceneJson: String): ScanProgress {
        check(nativeHandle != 0L) { "ScannerSession already closed" }
        val progressJson = nativeIngestScene(nativeHandle, ocrSceneJson)
        return ScanProgress.fromJson(progressJson)
    }

    @Synchronized
    override fun exportBoxV1Json(): String {
        check(nativeHandle != 0L) { "ScannerSession already closed" }
        return nativeExportBoxV1(nativeHandle)
    }

    @Synchronized
    override fun reset() {
        check(nativeHandle != 0L) { "ScannerSession already closed" }
        nativeReset(nativeHandle)
    }

    override fun version(): String = nativeVersion()

    @Synchronized
    override fun close() {
        if (nativeHandle != 0L) {
            nativeDestroySession(nativeHandle)
            nativeHandle = 0L
        }
    }

    companion object {
        @Volatile
        private var libraryLoaded = false

        fun ensureLoaded() {
            if (!libraryLoaded) {
                synchronized(this) {
                    if (!libraryLoaded) {
                        System.loadLibrary("gk_ffi")
                        libraryLoaded = true
                    }
                }
            }
        }

        fun create(catalogsJson: String): NativeScannerBridge {
            ensureLoaded()
            val handle = nativeCreateSession(catalogsJson)
            return NativeScannerBridge(handle)
        }

        @JvmStatic
        private external fun nativeVersion(): String

        @JvmStatic
        private external fun nativeCreateSession(catalogsJson: String): Long

        @JvmStatic
        private external fun nativeDestroySession(handle: Long)

        @JvmStatic
        private external fun nativeReset(handle: Long)

        @JvmStatic
        private external fun nativeIngestScene(handle: Long, ocrSceneJson: String): String

        @JvmStatic
        private external fun nativeExportBoxV1(handle: Long): String
    }
}
