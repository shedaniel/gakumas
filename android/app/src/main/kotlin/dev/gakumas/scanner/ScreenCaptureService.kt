package dev.gakumas.scanner

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.Image
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.SystemClock
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlin.math.abs

/**
 * Strictly read-only `MediaProjection` foreground service that passively captures settled
 * frames at ~1–2 FPS while the human user manually scrolls their Support / Memory / Idol lists.
 *
 * Security invariants:
 * - Read-only `VirtualDisplay` + `ImageReader` only.
 * - Zero `AccessibilityService`, zero `Instrumentation`, zero touch/gesture injection.
 * - Zero network access.
 */
class ScreenCaptureService : Service() {

    private var mediaProjection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var imageReader: ImageReader? = null
    private var captureThread: HandlerThread? = null
    private var captureHandler: Handler? = null

    private var lastSampledAtMs: Long = 0L
    private var previousLumaSample: IntArray? = null

    private val projectionCallback = object : MediaProjection.Callback() {
        override fun onStop() {
            stopCapture()
            stopSelf()
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopCapture()
                stopSelf()
                return START_NOT_STICKY
            }

            ACTION_START -> {
                val resultCode = intent.getIntExtra(EXTRA_RESULT_CODE, Activity.RESULT_CANCELED)
                val resultData = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    intent.getParcelableExtra(EXTRA_RESULT_DATA, Intent::class.java)
                } else {
                    @Suppress("DEPRECATION")
                    intent.getParcelableExtra(EXTRA_RESULT_DATA)
                }
                if (resultCode != Activity.RESULT_OK || resultData == null) {
                    stopSelf()
                    return START_NOT_STICKY
                }
                startForeground(NOTIFICATION_ID, buildNotification())
                startCapture(resultCode, resultData)
            }
        }
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        stopCapture()
        super.onDestroy()
    }

    private fun startCapture(resultCode: Int, resultData: Intent) {
        stopCapture()

        val mgr = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        val projection = mgr.getMediaProjection(resultCode, resultData) ?: run {
            stopSelf()
            return
        }

        val metrics = resources.displayMetrics
        // Scale down to <= 720px on the short edge for fast on-device OCR while preserving text clarity.
        val scale = minOf(1.0f, MAX_SHORT_EDGE_PX.toFloat() / minOf(metrics.widthPixels, metrics.heightPixels))
        val width = maxOf(1, (metrics.widthPixels * scale).toInt())
        val height = maxOf(1, (metrics.heightPixels * scale).toInt())

        val thread = HandlerThread("gk-capture-reader").apply { start() }
        val handler = Handler(thread.looper)

        val reader = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, /* maxImages = */ 2)
        reader.setOnImageAvailableListener({ r -> onImageAvailable(r, width, height) }, handler)

        projection.registerCallback(projectionCallback, handler)
        val display = projection.createVirtualDisplay(
            VIRTUAL_DISPLAY_NAME,
            width,
            height,
            metrics.densityDpi,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
            reader.surface,
            null,
            handler,
        )

        mediaProjection = projection
        imageReader = reader
        virtualDisplay = display
        captureThread = thread
        captureHandler = handler
        _isCapturing.value = true
    }

    private fun onImageAvailable(reader: ImageReader, width: Int, height: Int) {
        val image = reader.acquireLatestImage() ?: return
        try {
            val now = SystemClock.elapsedRealtime()
            if (now - lastSampledAtMs < MIN_FRAME_INTERVAL_MS) {
                return
            }
            val bitmap = imageToBitmap(image, width, height) ?: return
            try {
                // Cheap coarse luma-diff gate: skip frames while the user is actively scrolling.
                val sample = sampleCoarseLuma(bitmap)
                val prev = previousLumaSample
                previousLumaSample = sample
                if (prev != null && meanAbsDiff(prev, sample) > SCROLL_MOTION_THRESHOLD) {
                    return
                }
                lastSampledAtMs = now
                frameConsumer?.invoke(bitmap)
            } finally {
                bitmap.recycle()
            }
        } finally {
            image.close()
        }
    }

    private fun imageToBitmap(image: Image, width: Int, height: Int): Bitmap? {
        val plane = image.planes.firstOrNull() ?: return null
        val pixelStride = plane.pixelStride
        val rowStride = plane.rowStride
        if (pixelStride <= 0) return null
        val rowPadding = rowStride - pixelStride * width
        val paddedWidth = width + rowPadding / pixelStride
        val padded = Bitmap.createBitmap(paddedWidth, height, Bitmap.Config.ARGB_8888)
        padded.copyPixelsFromBuffer(plane.buffer)
        if (paddedWidth == width) {
            return padded
        }
        val cropped = Bitmap.createBitmap(padded, 0, 0, width, height)
        padded.recycle()
        return cropped
    }

    private fun sampleCoarseLuma(bitmap: Bitmap): IntArray {
        val cols = 16
        val rows = 16
        val out = IntArray(cols * rows)
        val stepX = maxOf(1, bitmap.width / cols)
        val stepY = maxOf(1, bitmap.height / rows)
        var k = 0
        for (r in 0 until rows) {
            val y = minOf(bitmap.height - 1, r * stepY)
            for (c in 0 until cols) {
                val x = minOf(bitmap.width - 1, c * stepX)
                val px = bitmap.getPixel(x, y)
                val luma = (((px shr 16) and 0xFF) * 3 + ((px shr 8) and 0xFF) * 6 + (px and 0xFF)) / 10
                out[k++] = luma
            }
        }
        return out
    }

    private fun meanAbsDiff(a: IntArray, b: IntArray): Float {
        if (a.size != b.size || a.isEmpty()) return 0f
        var sum = 0L
        for (i in a.indices) {
            sum += abs(a[i] - b[i])
        }
        return sum.toFloat() / a.size.toFloat()
    }

    private fun stopCapture() {
        _isCapturing.value = false
        previousLumaSample = null
        virtualDisplay?.release()
        virtualDisplay = null
        imageReader?.setOnImageAvailableListener(null, null)
        imageReader?.close()
        imageReader = null
        mediaProjection?.unregisterCallback(projectionCallback)
        mediaProjection?.stop()
        mediaProjection = null
        captureThread?.quitSafely()
        captureThread = null
        captureHandler = null
    }

    private fun buildNotification(): Notification {
        val mgr = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val channel = NotificationChannel(
            NOTIFICATION_CHANNEL_ID,
            getString(R.string.notification_channel_name),
            NotificationManager.IMPORTANCE_LOW,
        )
        mgr.createNotificationChannel(channel)

        return Notification.Builder(this, NOTIFICATION_CHANNEL_ID)
            .setContentTitle(getString(R.string.notification_title))
            .setContentText(getString(R.string.notification_body))
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .setOngoing(true)
            .build()
    }

    companion object {
        const val ACTION_START = "dev.gakumas.scanner.action.START_CAPTURE"
        const val ACTION_STOP = "dev.gakumas.scanner.action.STOP_CAPTURE"
        const val EXTRA_RESULT_CODE = "extra_result_code"
        const val EXTRA_RESULT_DATA = "extra_result_data"

        private const val NOTIFICATION_CHANNEL_ID = "gk_read_only_scan"
        private const val NOTIFICATION_ID = 6801
        private const val VIRTUAL_DISPLAY_NAME = "gk-readonly-scanner"

        /** ~1.5 FPS throttle (`650 ms` between settled OCR frames). */
        const val MIN_FRAME_INTERVAL_MS = 650L
        private const val MAX_SHORT_EDGE_PX = 720
        private const val SCROLL_MOTION_THRESHOLD = 14.0f

        private val _isCapturing = MutableStateFlow(false)
        val isCapturing: StateFlow<Boolean> = _isCapturing.asStateFlow()

        private val _progress = MutableStateFlow(ScanProgress())
        val progress: StateFlow<ScanProgress> = _progress.asStateFlow()

        /**
         * Callback invoked on the capture worker thread for each settled frame.
         * Wire your on-device OCR recognizer (ML Kit Japanese / PP-OCRv5 mobile ONNX) here
         * to emit `SceneItem[]` JSON into [ScannerBridge.ingestScene] and call [publishProgress].
         */
        @Volatile
        var frameConsumer: ((Bitmap) -> Unit)? = null

        fun publishProgress(progress: ScanProgress) {
            _progress.value = progress
        }

        fun startIntent(context: Context, resultCode: Int, resultData: Intent): Intent =
            Intent(context, ScreenCaptureService::class.java).apply {
                action = ACTION_START
                putExtra(EXTRA_RESULT_CODE, resultCode)
                putExtra(EXTRA_RESULT_DATA, resultData)
            }

        fun stopIntent(context: Context): Intent =
            Intent(context, ScreenCaptureService::class.java).apply {
                action = ACTION_STOP
            }
    }
}
