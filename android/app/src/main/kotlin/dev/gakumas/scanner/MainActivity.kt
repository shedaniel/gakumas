package dev.gakumas.scanner

import android.app.Activity
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.media.projection.MediaProjectionManager
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import java.nio.charset.StandardCharsets

/**
 * Minimal read-only Companion Scanner Activity.
 *
 * Design invariants (`docs/public-release.md`):
 * - Zero manual card/ability ticking UI.
 * - Zero automated game input (`MediaProjection` read-only capture only).
 * - Zero `INTERNET` permission: exports `#box=v1.<payload>` locally via `Intent.ACTION_VIEW`,
 *   clipboard, or local `.json` document export.
 */
class MainActivity : ComponentActivity() {

    private var scannerBridge: ScannerBridge? = null
    private var pendingJsonExport: String? = null

    private val projectionLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        val data = result.data
        if (result.resultCode == Activity.RESULT_OK && data != null) {
            startForegroundService(ScreenCaptureService.startIntent(this, result.resultCode, data))
        } else {
            toast("Screen capture permission declined")
        }
    }

    private val exportJsonLauncher = registerForActivityResult(
        ActivityResultContracts.CreateDocument("application/json"),
    ) { uri ->
        val payload = pendingJsonExport ?: return@registerForActivityResult
        pendingJsonExport = null
        if (uri == null) return@registerForActivityResult
        runCatching {
            contentResolver.openOutputStream(uri)?.use { out ->
                out.write(payload.toByteArray(StandardCharsets.UTF_8))
            }
        }.onSuccess {
            toast("Saved box_v1.json")
        }.onFailure { err ->
            toast("Export failed: ${err.message}")
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        // Attempt to initialize native `libgk_ffi.so` if bundled in jniLibs/.
        scannerBridge = runCatching {
            val catalogsJson = loadBundledCatalogsJson()
            NativeScannerBridge.create(catalogsJson)
        }.getOrNull()

        setContent {
            MaterialTheme {
                Surface(modifier = Modifier.fillMaxSize()) {
                    ScannerScreen(
                        onStartScan = ::requestMediaProjection,
                        onStopScan = ::stopScan,
                        onOpenOptimizer = ::openInOptimizer,
                        onCopyLink = ::copyFragmentLink,
                        onExportJson = ::exportJsonFile,
                        onReset = ::resetSession,
                    )
                }
            }
        }
    }

    override fun onDestroy() {
        scannerBridge?.close()
        scannerBridge = null
        super.onDestroy()
    }

    private fun loadBundledCatalogsJson(): String {
        return runCatching {
            assets.open("master_catalogs.json").bufferedReader(StandardCharsets.UTF_8).use { it.readText() }
        }.getOrDefault("{}")
    }

    private fun currentBoxV1Json(): String {
        val bridge = scannerBridge
        if (bridge != null) {
            return bridge.exportBoxV1Json()
        }
        return """{"schema":"box_v1","supports":[],"memories":[]}"""
    }

    private fun requestMediaProjection() {
        val mgr = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        projectionLauncher.launch(mgr.createScreenCaptureIntent())
    }

    private fun stopScan() {
        startService(ScreenCaptureService.stopIntent(this))
    }

    private fun openInOptimizer(baseUrl: String) {
        runCatching {
            val json = currentBoxV1Json()
            val url = BoxV1Exporter.openInOptimizer(this, baseUrl, json)
            if (url.length > BoxV1Exporter.FRAGMENT_WARN_CHARS) {
                toast("Large box (${url.length} chars) — consider Copy Link or Export .json")
            }
        }.onFailure { err ->
            toast("Could not open optimizer: ${err.message}")
        }
    }

    private fun copyFragmentLink(baseUrl: String) {
        runCatching {
            val json = currentBoxV1Json()
            val url = BoxV1Exporter.buildOptimizerUrl(baseUrl, json)
            val cm = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
            cm.setPrimaryClip(ClipData.newPlainText("Gakumas box_v1 link", url))
            toast("Copied #box=v1 link (${url.length} chars)")
        }.onFailure { err ->
            toast("Copy failed: ${err.message}")
        }
    }

    private fun exportJsonFile() {
        runCatching {
            pendingJsonExport = currentBoxV1Json()
            exportJsonLauncher.launch("box_v1.json")
        }.onFailure { err ->
            toast("Export failed: ${err.message}")
        }
    }

    private fun resetSession() {
        scannerBridge?.reset()
        ScreenCaptureService.publishProgress(ScanProgress())
        toast("Scanner session cleared")
    }

    private fun toast(msg: String) {
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show()
    }
}

@Composable
private fun ScannerScreen(
    onStartScan: () -> Unit,
    onStopScan: () -> Unit,
    onOpenOptimizer: (String) -> Unit,
    onCopyLink: (String) -> Unit,
    onExportJson: () -> Unit,
    onReset: () -> Unit,
) {
    val capturing by ScreenCaptureService.isCapturing.collectAsState()
    val progress by ScreenCaptureService.progress.collectAsState()
    var optimizerUrl by remember { mutableStateOf(BoxV1Exporter.DEFAULT_OPTIMIZER_BASE_URL) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Text(
            text = "Gakumas Companion Scanner",
            style = MaterialTheme.typography.headlineSmall,
        )
        Text(
            text = "Strictly read-only passive scanner. Start scan, switch to the game, and scroll your own Support, Memory, and Idol screens manually.",
            style = MaterialTheme.typography.bodyMedium,
        )

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Button(
                onClick = if (capturing) onStopScan else onStartScan,
                modifier = Modifier.weight(1f),
            ) {
                Text(if (capturing) "Stop Scan" else "Start Scan")
            }
            OutlinedButton(onClick = onReset) {
                Text("Reset")
            }
        }

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Text("Live Scan Progress", style = MaterialTheme.typography.titleMedium)
                Text("Supports: ${progress.supportsCount}")
                Text("Memories: ${progress.memoriesCount}")
                Text("Idols: ${progress.idolsCount}")
                Text("Screen: ${progress.screenKind} (frames: ${progress.framesIngested})")
            }
        }

        OutlinedTextField(
            value = optimizerUrl,
            onValueChange = { optimizerUrl = it },
            label = { Text("Static Optimizer URL") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )

        Spacer(modifier = Modifier.height(4.dp))

        Button(
            onClick = { onOpenOptimizer(optimizerUrl) },
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text("Open in Optimizer")
        }

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            OutlinedButton(
                onClick = { onCopyLink(optimizerUrl) },
                modifier = Modifier.weight(1f),
            ) {
                Text("Copy #box=v1 Link")
            }
            OutlinedButton(
                onClick = onExportJson,
                modifier = Modifier.weight(1f),
            ) {
                Text("Export .json")
            }
        }
    }
}
