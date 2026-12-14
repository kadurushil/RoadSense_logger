package com.bajajauto.roadsense.vision

import android.graphics.ImageFormat
import android.media.Image
import android.media.ImageReader
import android.os.Handler
import android.os.HandlerThread
import android.os.Process
import android.os.SystemClock
import android.view.Surface
import com.bajajauto.roadsense.logging.AppLogger
import com.bajajauto.roadsense.vision.preprocess.YuvFrameScratchBuffer
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong

/**
 * Non-blocking Camera2 YUV_420_888 frame tap.
 * Copies image planes into pre-allocated [YuvFrameScratchBuffer] and closes [Image]
 * immediately (< 1.5 ms) so Camera2 HAL / MediaRecorder buffers are never stalled.
 */
class VisionFrameTap(
    val width: Int,
    val height: Int,
    private val rotationProvider: () -> Int,
    private val minIntervalNsProvider: () -> Long,
    private val isPausedProvider: () -> Boolean,
    private val targetAspectProvider: () -> Float = { 0f },
    private val onFrameReady: (YuvFrameScratchBuffer) -> Unit
) {
    companion object {
        private const val TAG = "VisionFrameTap"
    }

    private val isInferenceBusy = AtomicBoolean(false)
    private val isStarted = AtomicBoolean(false)
    private val droppedBusyCounter = AtomicLong(0L)
    private val droppedCadenceCounter = AtomicLong(0L)
    private val droppedPausedCounter = AtomicLong(0L)
    private val totalCallbackCounter = AtomicLong(0L)
    private val dispatchedCounter = AtomicLong(0L)
    @Volatile
    private var lastDispatchedNs: Long = 0L
    @Volatile
    var lastCopyMs: Float = 0f
        private set
    @Volatile
    var lastFrameGapMs: Float = 0f
        private set

    private var grabThread: HandlerThread? = null
    private var grabHandler: Handler? = null
    private var imageReader: ImageReader? = null

    private val scratchBuffer = YuvFrameScratchBuffer(width * height)

    val surface: Surface?
        get() = imageReader?.surface

    val droppedBusyFrames: Long
        get() = droppedBusyCounter.get()

    val droppedCadenceFrames: Long
        get() = droppedCadenceCounter.get()

    val droppedPausedFrames: Long
        get() = droppedPausedCounter.get()

    val totalCallbacks: Long
        get() = totalCallbackCounter.get()

    val dispatchedFrames: Long
        get() = dispatchedCounter.get()

    fun resetDroppedCounter() {
        droppedBusyCounter.set(0L)
        droppedCadenceCounter.set(0L)
        droppedPausedCounter.set(0L)
        totalCallbackCounter.set(0L)
        dispatchedCounter.set(0L)
    }

    fun start(): Surface {
        if (isStarted.get()) {
            imageReader?.surface?.let { if (it.isValid) return it }
        }
        stop()

        val thread = HandlerThread("Vision-Grab", Process.THREAD_PRIORITY_DEFAULT).apply { start() }
        val handler = Handler(thread.looper)
        val reader = ImageReader.newInstance(width, height, ImageFormat.YUV_420_888, 2)

        reader.setOnImageAvailableListener({ r ->
            var image: Image? = null
            try {
                image = r.acquireLatestImage() ?: return@setOnImageAvailableListener
                totalCallbackCounter.incrementAndGet()

                if (!isStarted.get() || isPausedProvider()) {
                    droppedPausedCounter.incrementAndGet()
                    return@setOnImageAvailableListener
                }

                val tsNs = image.timestamp
                val hostMonoNs = SystemClock.elapsedRealtimeNanos()
                val minIntervalNs = minIntervalNsProvider()
                if (minIntervalNs == Long.MAX_VALUE) {
                    droppedPausedCounter.incrementAndGet()
                    return@setOnImageAvailableListener
                }
                // Allow 5 ms Camera2 HAL timestamp jitter tolerance for >=50 ms target intervals
                // so a 99.4 ms 3-frame gap isn't pushed out to 133 ms (7.5 FPS), while 66.7 ms still skips.
                val effectiveMinIntervalNs = if (minIntervalNs >= 50_000_000L) {
                    minIntervalNs - 5_000_000L
                } else {
                    minIntervalNs
                }
                if (lastDispatchedNs != 0L && (tsNs - lastDispatchedNs) < effectiveMinIntervalNs) {
                    droppedCadenceCounter.incrementAndGet()
                    return@setOnImageAvailableListener
                }

                if (!isInferenceBusy.compareAndSet(false, true)) {
                    droppedBusyCounter.incrementAndGet()
                    return@setOnImageAvailableListener
                }

                val copyStartNs = System.nanoTime()
                try {
                    copyImageToScratch(image, tsNs, hostMonoNs)
                    lastFrameGapMs = if (lastDispatchedNs != 0L) (tsNs - lastDispatchedNs) / 1_000_000f else 0f
                    lastDispatchedNs = tsNs
                } catch (e: Exception) {
                    isInferenceBusy.set(false)
                    AppLogger.w(TAG, "YUV plane copy error: ${e.message}")
                    return@setOnImageAvailableListener
                }

                // Close Image BEFORE dispatching inference so Camera2 buffer returns immediately
                image.close()
                image = null
                lastCopyMs = (System.nanoTime() - copyStartNs) / 1_000_000f
                dispatchedCounter.incrementAndGet()
                onFrameReady(scratchBuffer)
            } catch (e: Exception) {
                AppLogger.w(TAG, "onImageAvailable error: ${e.message}")
            } finally {
                try {
                    image?.close()
                } catch (_: Exception) {}
            }
        }, handler)

        grabThread = thread
        grabHandler = handler
        imageReader = reader
        lastDispatchedNs = 0L
        isInferenceBusy.set(false)
        isStarted.set(true)
        AppLogger.i(TAG, "Started VisionFrameTap (${width}x${height} YUV_420_888, maxImages=2)")
        return reader.surface
    }

    fun markInferenceComplete() {
        isInferenceBusy.set(false)
    }

    private fun copyImageToScratch(image: Image, timestampNs: Long, hostCaptureMonoNs: Long) {
        val planes = image.planes
        val yBuf = planes[0].buffer
        val uBuf = planes[1].buffer
        val vBuf = planes[2].buffer

        val yLen = yBuf.remaining()
        val uLen = uBuf.remaining()
        val vLen = vBuf.remaining()

        scratchBuffer.ensureCapacity(yLen, uLen, vLen)
        yBuf.get(scratchBuffer.yBytes, 0, yLen)
        uBuf.get(scratchBuffer.uBytes, 0, uLen)
        vBuf.get(scratchBuffer.vBytes, 0, vLen)

        scratchBuffer.width = image.width
        scratchBuffer.height = image.height
        scratchBuffer.yRowStride = planes[0].rowStride
        scratchBuffer.uvRowStride = planes[1].rowStride
        scratchBuffer.uvPixelStride = planes[1].pixelStride
        scratchBuffer.timestampNs = timestampNs
        scratchBuffer.hostCaptureMonoNs = hostCaptureMonoNs
        scratchBuffer.rotationDeg = rotationProvider()
        scratchBuffer.targetAspectRatio = targetAspectProvider()
    }

    fun stop() {
        isStarted.set(false)
        isInferenceBusy.set(false)
        try {
            imageReader?.setOnImageAvailableListener(null, null)
            imageReader?.close()
        } catch (_: Exception) {}
        imageReader = null

        grabThread?.quitSafely()
        try {
            grabThread?.join(500)
        } catch (_: InterruptedException) {}
        grabThread = null
        grabHandler = null
        AppLogger.i(TAG, "Stopped VisionFrameTap")
    }
}
