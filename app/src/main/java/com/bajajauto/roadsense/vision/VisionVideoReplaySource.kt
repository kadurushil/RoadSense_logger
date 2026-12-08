package com.bajajauto.roadsense.vision

import android.graphics.Bitmap
import android.media.Image
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaExtractor
import android.media.MediaFormat
import android.media.MediaMetadataRetriever
import com.bajajauto.roadsense.logging.AppLogger
import com.bajajauto.roadsense.vision.preprocess.YuvFrameScratchBuffer
import java.io.File
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong

/**
 * Deterministic MP4 replay source using hardware [MediaCodec] decoding to `YUV_420_888` [Image]s.
 * Paces playback at 1x real-time (30 FPS) and dispatches frames into [YuvFrameScratchBuffer]
 * at the active [minIntervalNsProvider] cadence so benchmarks see identical road scenes.
 */
class VisionVideoReplaySource(
    private val videoFile: File,
    private val minIntervalNsProvider: () -> Long,
    private val isPausedProvider: () -> Boolean,
    private val onFrameReady: (YuvFrameScratchBuffer) -> Unit,
    private val onPreviewBitmapReady: (Bitmap) -> Unit
) {
    companion object {
        private const val TAG = "VisionVideoReplay"
        private const val TIMEOUT_US = 10_000L
        private const val PREVIEW_TARGET_W = 320
    }

    private val isRunning = AtomicBoolean(false)
    private val isInferenceBusy = AtomicBoolean(false)
    private val droppedBusyCounter = AtomicLong(0L)
    private val droppedCadenceCounter = AtomicLong(0L)
    private val droppedPausedCounter = AtomicLong(0L)
    private val totalDecodedCounter = AtomicLong(0L)
    private val dispatchedCounter = AtomicLong(0L)

    @Volatile
    var lastCopyMs: Float = 0f
        private set
    @Volatile
    var lastFrameGapMs: Float = 0f
        private set

    private var replayThread: Thread? = null
    private val scratchBuffer = YuvFrameScratchBuffer(1280 * 720)
    private var previewPixels: IntArray = IntArray(0)
    private var previewBitmapA: Bitmap? = null
    private var previewBitmapB: Bitmap? = null
    private var useBitmapA = true

    val droppedBusyFrames: Long get() = droppedBusyCounter.get()
    val droppedCadenceFrames: Long get() = droppedCadenceCounter.get()
    val droppedPausedFrames: Long get() = droppedPausedCounter.get()
    val totalCallbacks: Long get() = totalDecodedCounter.get()
    val dispatchedFrames: Long get() = dispatchedCounter.get()

    fun resetCounters() {
        droppedBusyCounter.set(0L)
        droppedCadenceCounter.set(0L)
        droppedPausedCounter.set(0L)
        totalDecodedCounter.set(0L)
        dispatchedCounter.set(0L)
    }

    fun start() {
        stop()
        if (!videoFile.exists() || !videoFile.canRead()) {
            throw IllegalStateException("Replay video missing or unreadable: ${videoFile.absolutePath}")
        }
        isRunning.set(true)
        isInferenceBusy.set(false)
        replayThread = Thread({ replayLoop() }, "Vision-Mp4Replay").apply {
            isDaemon = true
            start()
        }
    }

    fun markInferenceComplete() {
        isInferenceBusy.set(false)
    }

    fun stop() {
        isRunning.set(false)
        isInferenceBusy.set(false)
        val t = replayThread
        replayThread = null
        if (t != null && t !== Thread.currentThread()) {
            t.interrupt()
            try {
                t.join(1000)
            } catch (_: InterruptedException) {}
        }
    }

    private fun queryVideoRotationDeg(): Int {
        val mmr = MediaMetadataRetriever()
        return try {
            mmr.setDataSource(videoFile.absolutePath)
            val rot = mmr.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_ROTATION)?.toIntOrNull() ?: 0
            ((rot % 360) + 360) % 360
        } catch (_: Exception) {
            0
        } finally {
            try {
                mmr.release()
            } catch (_: Exception) {}
        }
    }

    private fun replayLoop() {
        val rotationDeg = queryVideoRotationDeg()
        var extractor: MediaExtractor? = null
        var codec: MediaCodec? = null

        try {
            extractor = MediaExtractor().apply { setDataSource(videoFile.absolutePath) }
            var videoTrack = -1
            var trackFormat: MediaFormat? = null
            for (i in 0 until extractor.trackCount) {
                val fmt = extractor.getTrackFormat(i)
                val mime = fmt.getString(MediaFormat.KEY_MIME) ?: ""
                if (mime.startsWith("video/")) {
                    videoTrack = i
                    trackFormat = fmt
                    break
                }
            }
            if (videoTrack < 0 || trackFormat == null) {
                throw IllegalStateException("No video track in ${videoFile.name}")
            }
            extractor.selectTrack(videoTrack)
            val mime = trackFormat.getString(MediaFormat.KEY_MIME)!!
            trackFormat.setInteger(
                MediaFormat.KEY_COLOR_FORMAT,
                MediaCodecInfo.CodecCapabilities.COLOR_FormatYUV420Flexible
            )

            codec = MediaCodec.createDecoderByType(mime).apply {
                configure(trackFormat, null, null, 0)
                start()
            }

            AppLogger.i(
                TAG,
                "Started MP4 replay: ${videoFile.name} (${trackFormat.getInteger(MediaFormat.KEY_WIDTH)}x${trackFormat.getInteger(MediaFormat.KEY_HEIGHT)}, rot=$rotationDeg)"
            )

            val bufferInfo = MediaCodec.BufferInfo()
            var inputDone = false
            var baseWallNs = 0L
            var basePtsUs = -1L
            var lastDispatchedPtsUs = -1L

            while (isRunning.get()) {
                if (!inputDone) {
                    val inIdx = codec.dequeueInputBuffer(TIMEOUT_US)
                    if (inIdx >= 0) {
                        val inBuf = codec.getInputBuffer(inIdx)
                        val sampleSize = if (inBuf != null) extractor.readSampleData(inBuf, 0) else -1
                        if (sampleSize < 0) {
                            codec.queueInputBuffer(inIdx, 0, 0, 0L, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                            inputDone = true
                        } else {
                            val ptsUs = extractor.sampleTime
                            codec.queueInputBuffer(inIdx, 0, sampleSize, ptsUs, 0)
                            extractor.advance()
                        }
                    }
                }

                val outIdx = codec.dequeueOutputBuffer(bufferInfo, TIMEOUT_US)
                if (outIdx >= 0) {
                    val isEos = (bufferInfo.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0
                    if (bufferInfo.size > 0 && isRunning.get()) {
                        totalDecodedCounter.incrementAndGet()
                        val ptsUs = bufferInfo.presentationTimeUs
                        if (basePtsUs < 0L) {
                            basePtsUs = ptsUs
                            baseWallNs = System.nanoTime()
                        } else {
                            val targetWallNs = baseWallNs + (ptsUs - basePtsUs) * 1000L
                            val waitMs = (targetWallNs - System.nanoTime()) / 1_000_000L
                            if (waitMs in 2L..200L) {
                                try {
                                    Thread.sleep(waitMs)
                                } catch (_: InterruptedException) {
                                    break
                                }
                            } else if (waitMs < -250L) {
                                // Resync clock if thread fell behind
                                basePtsUs = ptsUs
                                baseWallNs = System.nanoTime()
                            }
                        }

                        val paused = isPausedProvider()
                        val minIntervalNs = minIntervalNsProvider()
                        val sinceLastNs = if (lastDispatchedPtsUs < 0L) Long.MAX_VALUE else (ptsUs - lastDispatchedPtsUs) * 1000L

                        if (paused || minIntervalNs == Long.MAX_VALUE) {
                            droppedPausedCounter.incrementAndGet()
                            codec.releaseOutputBuffer(outIdx, false)
                        } else if (sinceLastNs < minIntervalNs) {
                            droppedCadenceCounter.incrementAndGet()
                            codec.releaseOutputBuffer(outIdx, false)
                        } else if (!isInferenceBusy.compareAndSet(false, true)) {
                            droppedBusyCounter.incrementAndGet()
                            codec.releaseOutputBuffer(outIdx, false)
                        } else {
                            val copyStartNs = System.nanoTime()
                            var img: Image? = null
                            var copiedOk = false
                            try {
                                img = codec.getOutputImage(outIdx)
                                if (img != null) {
                                    copyImageToScratch(img, ptsUs * 1000L, rotationDeg)
                                    lastFrameGapMs = if (lastDispatchedPtsUs >= 0L) {
                                        (ptsUs - lastDispatchedPtsUs) / 1000f
                                    } else {
                                        0f
                                    }
                                    lastDispatchedPtsUs = ptsUs
                                    copiedOk = true
                                }
                            } catch (e: Exception) {
                                AppLogger.w(TAG, "MP4 output image error: ${e.message}")
                            } finally {
                                try {
                                    img?.close()
                                } catch (_: Exception) {}
                                codec.releaseOutputBuffer(outIdx, false)
                            }

                            if (copiedOk) {
                                lastCopyMs = (System.nanoTime() - copyStartNs) / 1_000_000f
                                dispatchedCounter.incrementAndGet()
                                renderPreviewBitmap(scratchBuffer)?.let(onPreviewBitmapReady)
                                onFrameReady(scratchBuffer)
                            } else {
                                isInferenceBusy.set(false)
                            }
                        }
                    } else {
                        codec.releaseOutputBuffer(outIdx, false)
                    }

                    if (isEos && isRunning.get()) {
                        AppLogger.i(TAG, "MP4 reached EOS; looping playback from start")
                        extractor.seekTo(0L, MediaExtractor.SEEK_TO_CLOSEST_SYNC)
                        codec.flush()
                        inputDone = false
                        basePtsUs = -1L
                        lastDispatchedPtsUs = -1L
                    }
                }
            }
        } catch (e: Exception) {
            if (isRunning.get()) {
                AppLogger.e(TAG, "MP4 replay loop failed: ${e.message}", e)
            }
        } finally {
            try {
                codec?.stop()
                codec?.release()
            } catch (_: Exception) {}
            try {
                extractor?.release()
            } catch (_: Exception) {}
            AppLogger.i(TAG, "Stopped MP4 replay source")
        }
    }

    private fun copyImageToScratch(image: Image, timestampNs: Long, rotationDeg: Int) {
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
        scratchBuffer.rotationDeg = rotationDeg
    }

    private fun renderPreviewBitmap(scratch: YuvFrameScratchBuffer): Bitmap? {
        val srcW = scratch.width
        val srcH = scratch.height
        if (srcW <= 0 || srcH <= 0) return null

        val rot = ((scratch.rotationDeg % 360) + 360) % 360
        val rotW = if (rot == 90 || rot == 270) srcH else srcW
        val rotH = if (rot == 90 || rot == 270) srcW else srcH

        val dstW = PREVIEW_TARGET_W
        val dstH = ((rotH.toFloat() / rotW.toFloat()) * dstW).toInt().coerceAtLeast(1)

        if (previewPixels.size != dstW * dstH) {
            previewPixels = IntArray(dstW * dstH)
            previewBitmapA = Bitmap.createBitmap(dstW, dstH, Bitmap.Config.ARGB_8888)
            previewBitmapB = Bitmap.createBitmap(dstW, dstH, Bitmap.Config.ARGB_8888)
        }

        val yBytes = scratch.yBytes
        val uBytes = scratch.uBytes
        val vBytes = scratch.vBytes
        val yStride = scratch.yRowStride
        val uvStride = scratch.uvRowStride
        val uvPix = scratch.uvPixelStride
        val maxY = yBytes.size - 1
        val maxUv = minOf(uBytes.size, vBytes.size) - 1

        var out = 0
        for (dy in 0 until dstH) {
            val ry = dy * rotH / dstH
            for (dx in 0 until dstW) {
                val rx = dx * rotW / dstW
                val sx: Int
                val sy: Int
                when (rot) {
                    90 -> {
                        sx = ry
                        sy = srcH - 1 - rx
                    }
                    180 -> {
                        sx = srcW - 1 - rx
                        sy = srcH - 1 - ry
                    }
                    270 -> {
                        sx = srcW - 1 - ry
                        sy = rx
                    }
                    else -> {
                        sx = rx
                        sy = ry
                    }
                }
                val yIdx = (sy * yStride + sx).coerceIn(0, maxY)
                val uvIdx = ((sy shr 1) * uvStride + (sx shr 1) * uvPix).coerceIn(0, maxUv)
                val y = yBytes[yIdx].toInt() and 0xFF
                val u = (uBytes[uvIdx].toInt() and 0xFF) - 128
                val v = (vBytes[uvIdx].toInt() and 0xFF) - 128

                var r = y + ((359 * v) shr 8)
                var g = y - ((88 * u + 183 * v) shr 8)
                var b = y + ((454 * u) shr 8)
                if (r < 0) r = 0 else if (r > 255) r = 255
                if (g < 0) g = 0 else if (g > 255) g = 255
                if (b < 0) b = 0 else if (b > 255) b = 255

                previewPixels[out++] = (0xFF shl 24) or (r shl 16) or (g shl 8) or b
            }
        }

        val bmp = if (useBitmapA) previewBitmapA!! else previewBitmapB!!
        useBitmapA = !useBitmapA
        bmp.setPixels(previewPixels, 0, dstW, 0, 0, dstW, dstH)
        return bmp
    }
}
