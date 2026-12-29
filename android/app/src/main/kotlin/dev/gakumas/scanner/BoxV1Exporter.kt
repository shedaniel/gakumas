package dev.gakumas.scanner

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.util.Base64
import java.io.ByteArrayOutputStream
import java.nio.charset.StandardCharsets
import java.util.zip.Deflater

/**
 * Pure Kotlin `box_v1` wire encoder and zero-network browser handoff.
 *
 * Wire format (matches `tools/box_v1.py` and `site/src/lib/boxV1.ts` byte-for-byte):
 *   `#box=v1.<base64url_nopad(deflate_raw_level9(utf8_minified_json))>`
 *
 * Opening the static web optimizer via [Intent.ACTION_VIEW] puts the payload strictly in
 * the URL fragment (`#box=...`) and requires ZERO `INTERNET` permission.
 */
object BoxV1Exporter {
    const val FRAGMENT_PREFIX = "#box=v1."
    const val SHARE_PREFIX = "v1."

    /**
     * Conservative deep-link length threshold (`docs/public-release.md` §3.4).
     * Above this size, offer clipboard share-string or `.json` file export alongside the deep-link.
     */
    const val FRAGMENT_WARN_CHARS = 28_000

    /**
     * Default static web optimizer base URL (user-configurable in the UI).
     */
    const val DEFAULT_OPTIMIZER_BASE_URL = "https://gakumas-optimizer.example.invalid/"

    /**
     * Compress UTF-8 bytes with raw DEFLATE (RFC 1951, level 9, nowrap=true).
     */
    fun deflateRawLevel9(input: ByteArray): ByteArray {
        val deflater = Deflater(Deflater.BEST_COMPRESSION, /* nowrap = */ true)
        return try {
            deflater.setInput(input)
            deflater.finish()
            val out = ByteArrayOutputStream(maxOf(64, input.size / 4))
            val buf = ByteArray(4096)
            while (!deflater.finished()) {
                val count = deflater.deflate(buf)
                if (count == 0 && deflater.needsInput()) {
                    break
                }
                if (count > 0) {
                    out.write(buf, 0, count)
                }
            }
            out.toByteArray()
        } finally {
            deflater.end()
        }
    }

    /**
     * Encode canonical minified `box_v1` JSON into a `#box=v1.<payload>` URL fragment.
     */
    fun encodeFragment(boxV1MinifiedJson: String): String {
        val compressed = deflateRawLevel9(boxV1MinifiedJson.toByteArray(StandardCharsets.UTF_8))
        val b64 = Base64.encodeToString(
            compressed,
            Base64.URL_SAFE or Base64.NO_PADDING or Base64.NO_WRAP,
        )
        return "$FRAGMENT_PREFIX$b64"
    }

    /**
     * Encode canonical minified `box_v1` JSON into a `v1.<payload>` clipboard share string.
     */
    fun encodeShareString(boxV1MinifiedJson: String): String {
        val fragment = encodeFragment(boxV1MinifiedJson)
        return "$SHARE_PREFIX${fragment.removePrefix(FRAGMENT_PREFIX)}"
    }

    /**
     * Build the full static optimizer URL with `#box=v1.<payload>` strictly in the fragment.
     */
    fun buildOptimizerUrl(optimizerBaseUrl: String, boxV1MinifiedJson: String): String {
        val cleanBase = optimizerBaseUrl.trim().substringBefore('#')
        val fragment = encodeFragment(boxV1MinifiedJson)
        return "$cleanBase$fragment"
    }

    /**
     * Launch the user's system browser directly into the static web optimizer.
     * Uses `Intent.ACTION_VIEW` with zero `INTERNET` permission in this app.
     */
    fun openInOptimizer(
        context: Context,
        optimizerBaseUrl: String,
        boxV1MinifiedJson: String,
    ): String {
        val url = buildOptimizerUrl(optimizerBaseUrl, boxV1MinifiedJson)
        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url)).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        context.startActivity(intent)
        return url
    }
}
