package com.bajajauto.roadsense.vision.preprocess

import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.min
import kotlin.math.roundToInt

enum class TensorInputFormat {
    UINT8,
    INT8,
    FLOAT32
}

/**
 * Reusable pre-allocated YUV_420_888 scratch buffer populated on the ImageReader callback thread
 * so Image.close() completes in < 4 ms without blocking Camera2 buffers.
 */
class YuvFrameScratchBuffer(initialCapacityBytes: Int = 640 * 360) {
    var yBytes = ByteArray(initialCapacityBytes)
        private set
    var uBytes = ByteArray(initialCapacityBytes / 2)
        private set
    var vBytes = ByteArray(initialCapacityBytes / 2)
        private set

    var width: Int = 0
    var height: Int = 0
    var yRowStride: Int = 0
    var uvRowStride: Int = 0
    var uvPixelStride: Int = 1
    var timestampNs: Long = 0L
    /** Host monotonic capture timestamp (`SystemClock.elapsedRealtimeNanos()`) matching Radar clock domain. */
    var hostCaptureMonoNs: Long = 0L
    var rotationDeg: Int = 0
    /** Target preview stream aspect ratio (landscape width/height, e.g. 16/9 = 1.778f); 0f = no crop. */
    var targetAspectRatio: Float = 0f

    fun ensureCapacity(yLen: Int, uLen: Int, vLen: Int) {
        if (yBytes.size < yLen) yBytes = ByteArray(yLen)
        if (uBytes.size < uLen) uBytes = ByteArray(uLen)
        if (vBytes.size < vLen) vBytes = ByteArray(vLen)
    }
}

data class LetterboxTransform(
    val inputSize: Int,
    val rotatedWidth: Int,
    val rotatedHeight: Int,
    val scaledWidth: Int,
    val scaledHeight: Int,
    val padX: Int,
    val padY: Int
) {
    fun unletterboxX(normX: Float): Float {
        if (scaledWidth <= 0) return normX.coerceIn(0f, 1f)
        return ((normX * inputSize - padX) / scaledWidth.toFloat()).coerceIn(0f, 1f)
    }

    fun unletterboxY(normY: Float): Float {
        if (scaledHeight <= 0) return normY.coerceIn(0f, 1f)
        return ((normY * inputSize - padY) / scaledHeight.toFloat()).coerceIn(0f, 1f)
    }
}

/**
 * High-speed, Zero-GC single-pass fixed-point YUV_420_888 -> RGB + Rotation + Letterbox preprocessor.
 *
 * Optimization notes:
 * - Precomputes 256-entry quantization LUTs and row/column coordinate offset tables.
 * - Writes pixels into a pre-allocated JVM heap ByteArray/FloatArray and executes ONE bulk transfer
 *   into [outputBuffer], eliminating 307,200+ JNI/DirectByteBuffer bounds-check calls per frame.
 * - Splits each row into [left pad | branchless active pixels | right pad] via System.arraycopy.
 */
class YuvLetterboxPreprocessor(
    val inputSize: Int,
    val inputFormat: TensorInputFormat,
    quantScale: Float = 1f / 255f,
    quantZeroPoint: Int = -128
) {
    private val totalElements = inputSize * inputSize * 3
    val outputBuffer: ByteBuffer = ByteBuffer.allocateDirect(
        totalElements * if (inputFormat == TensorInputFormat.FLOAT32) 4 else 1
    ).order(ByteOrder.nativeOrder())

    private val heapBytes = if (inputFormat == TensorInputFormat.FLOAT32) ByteArray(0) else ByteArray(totalElements)
    private val heapFloats = if (inputFormat == TensorInputFormat.FLOAT32) FloatArray(totalElements) else FloatArray(0)

    private val rxMap = IntArray(inputSize)
    private val ryMap = IntArray(inputSize)

    // Precomputed source index mappings for branchless inner pixel loop
    private val syRow0or180 = IntArray(inputSize)
    private val sxCol0or180 = IntArray(inputSize)
    private val uvXCol0or180 = IntArray(inputSize)
    private val sxRow90or270 = IntArray(inputSize)
    private val yColOff90or270 = IntArray(inputSize)
    private val uvColOff90or270 = IntArray(inputSize)

    private val byteLut = ByteArray(256)
    private val floatLut = FloatArray(256)

    private val padRowBytes: ByteArray
    private val padRowFloats: FloatArray

    private var cachedSrcW = -1
    private var cachedSrcH = -1
    private var cachedRot = -1
    private var cachedYStride = -1
    private var cachedUvStride = -1
    private var cachedUvPixStride = -1
    private var cachedTargetAspect = -1f
    private var cachedTransform = LetterboxTransform(inputSize, inputSize, inputSize, inputSize, inputSize, 0, 0)

    init {
        val safeScale = if (quantScale > 0f) quantScale else 1f / 255f
        val isByteDomainScale = safeScale > 0.25f
        for (v in 0..255) {
            floatLut[v] = v / 255f
            if (inputFormat == TensorInputFormat.INT8) {
                val floatVal = if (isByteDomainScale) v.toFloat() else v / 255f
                byteLut[v] = (floatVal / safeScale + quantZeroPoint).roundToInt().coerceIn(-128, 127).toByte()
            } else {
                byteLut[v] = v.toByte()
            }
        }
        val padByte = byteLut[114]
        val padFloat = floatLut[114]
        padRowBytes = if (inputFormat == TensorInputFormat.FLOAT32) ByteArray(0) else ByteArray(inputSize * 3) { padByte }
        padRowFloats = if (inputFormat == TensorInputFormat.FLOAT32) FloatArray(inputSize * 3) { padFloat } else FloatArray(0)
    }

    fun computeTransform(
        srcWidth: Int,
        srcHeight: Int,
        rotationDeg: Int,
        targetAspectRatio: Float = 0f
    ): LetterboxTransform {
        return ensureCoordinateMaps(
            srcWidth = srcWidth,
            srcHeight = srcHeight,
            yRowStride = srcWidth,
            uvRowStride = srcWidth / 2,
            uvPixelStride = 1,
            rotationDeg = rotationDeg,
            targetAspectRatio = targetAspectRatio,
            updateStrides = false
        )
    }

    private fun ensureCoordinateMaps(
        srcWidth: Int,
        srcHeight: Int,
        yRowStride: Int,
        uvRowStride: Int,
        uvPixelStride: Int,
        rotationDeg: Int,
        targetAspectRatio: Float,
        updateStrides: Boolean
    ): LetterboxTransform {
        val normRot = ((rotationDeg % 360) + 360) % 360
        val geomChanged = srcWidth != cachedSrcW ||
            srcHeight != cachedSrcH ||
            normRot != cachedRot ||
            kotlin.math.abs(targetAspectRatio - cachedTargetAspect) > 1e-4f
        val stridesChanged = updateStrides && (
            yRowStride != cachedYStride ||
                uvRowStride != cachedUvStride ||
                uvPixelStride != cachedUvPixStride
            )

        if (!geomChanged && !stridesChanged) {
            return cachedTransform
        }

        // Center-crop raw sensor/YUV stream to match Camera2 Preview aspect ratio (e.g. 4:3 640x480 -> 16:9 640x360)
        // so YOLO boxes and IPM rays match the on-screen Preview FOV 1:1 in both Portrait and Landscape.
        val cropW: Int
        val cropH: Int
        val cropX: Int
        val cropY: Int
        val srcAspect = if (srcHeight > 0) srcWidth.toFloat() / srcHeight.toFloat() else 0f
        if (targetAspectRatio > 0.1f && srcAspect > 0.1f && kotlin.math.abs(srcAspect - targetAspectRatio) > 0.02f) {
            if (srcAspect < targetAspectRatio) {
                cropW = srcWidth
                cropH = ((srcWidth / targetAspectRatio).roundToInt() and 1.inv()).coerceIn(2, srcHeight)
                cropX = 0
                cropY = ((srcHeight - cropH) / 2) and 1.inv()
            } else {
                cropH = srcHeight
                cropW = ((srcHeight * targetAspectRatio).roundToInt() and 1.inv()).coerceIn(2, srcWidth)
                cropX = ((srcWidth - cropW) / 2) and 1.inv()
                cropY = 0
            }
        } else {
            cropW = srcWidth
            cropH = srcHeight
            cropX = 0
            cropY = 0
        }

        val rotW = if (normRot == 90 || normRot == 270) cropH else cropW
        val rotH = if (normRot == 90 || normRot == 270) cropW else cropH

        val scale = min(inputSize / rotW.toFloat(), inputSize / rotH.toFloat())
        val scaledW = (rotW * scale).roundToInt().coerceIn(1, inputSize)
        val scaledH = (rotH * scale).roundToInt().coerceIn(1, inputSize)
        val padX = (inputSize - scaledW) / 2
        val padY = (inputSize - scaledH) / 2

        for (dx in 0 until inputSize) {
            val activeX = dx - padX
            rxMap[dx] = if (activeX in 0 until scaledW) {
                (activeX * rotW / scaledW).coerceIn(0, rotW - 1)
            } else {
                -1
            }
        }
        for (dy in 0 until inputSize) {
            val activeY = dy - padY
            ryMap[dy] = if (activeY in 0 until scaledH) {
                (activeY * rotH / scaledH).coerceIn(0, rotH - 1)
            } else {
                -1
            }
        }

        when (normRot) {
            0 -> {
                for (dy in 0 until inputSize) {
                    val ry = ryMap[dy]
                    syRow0or180[dy] = if (ry >= 0) cropY + ry else -1
                }
                for (dx in 0 until inputSize) {
                    val rx = rxMap[dx]
                    val sx = if (rx >= 0) cropX + rx else -1
                    sxCol0or180[dx] = sx
                    uvXCol0or180[dx] = if (sx >= 0) (sx shr 1) * uvPixelStride else 0
                }
            }
            180 -> {
                for (dy in 0 until inputSize) {
                    val ry = ryMap[dy]
                    syRow0or180[dy] = if (ry >= 0) (cropY + cropH - 1 - ry) else -1
                }
                for (dx in 0 until inputSize) {
                    val rx = rxMap[dx]
                    val sx = if (rx >= 0) (cropX + cropW - 1 - rx) else -1
                    sxCol0or180[dx] = sx
                    uvXCol0or180[dx] = if (sx >= 0) (sx shr 1) * uvPixelStride else 0
                }
            }
            90 -> {
                for (dy in 0 until inputSize) {
                    val ry = ryMap[dy]
                    sxRow90or270[dy] = if (ry >= 0) cropX + ry else -1
                }
                for (dx in 0 until inputSize) {
                    val rx = rxMap[dx]
                    val sy = if (rx >= 0) (cropY + cropH - 1 - rx) else -1
                    yColOff90or270[dx] = if (sy >= 0) sy * yRowStride else 0
                    uvColOff90or270[dx] = if (sy >= 0) (sy shr 1) * uvRowStride else 0
                }
            }
            else -> { // 270
                for (dy in 0 until inputSize) {
                    val ry = ryMap[dy]
                    sxRow90or270[dy] = if (ry >= 0) (cropX + cropW - 1 - ry) else -1
                }
                for (dx in 0 until inputSize) {
                    val rx = rxMap[dx]
                    val sy = if (rx >= 0) cropY + rx else -1
                    yColOff90or270[dx] = if (sy >= 0) sy * yRowStride else 0
                    uvColOff90or270[dx] = if (sy >= 0) (sy shr 1) * uvRowStride else 0
                }
            }
        }

        cachedSrcW = srcWidth
        cachedSrcH = srcHeight
        cachedRot = normRot
        cachedTargetAspect = targetAspectRatio
        if (updateStrides) {
            cachedYStride = yRowStride
            cachedUvStride = uvRowStride
            cachedUvPixStride = uvPixelStride
        }
        cachedTransform = LetterboxTransform(
            inputSize = inputSize,
            rotatedWidth = rotW,
            rotatedHeight = rotH,
            scaledWidth = scaledW,
            scaledHeight = scaledH,
            padX = padX,
            padY = padY
        )
        return cachedTransform
    }

    fun process(scratch: YuvFrameScratchBuffer): LetterboxTransform {
        return process(
            yBytes = scratch.yBytes,
            uBytes = scratch.uBytes,
            vBytes = scratch.vBytes,
            srcWidth = scratch.width,
            srcHeight = scratch.height,
            yRowStride = scratch.yRowStride,
            uvRowStride = scratch.uvRowStride,
            uvPixelStride = scratch.uvPixelStride,
            rotationDeg = scratch.rotationDeg,
            targetAspectRatio = scratch.targetAspectRatio
        )
    }

    fun process(
        yBytes: ByteArray,
        uBytes: ByteArray,
        vBytes: ByteArray,
        srcWidth: Int,
        srcHeight: Int,
        yRowStride: Int,
        uvRowStride: Int,
        uvPixelStride: Int,
        rotationDeg: Int,
        targetAspectRatio: Float = 0f
    ): LetterboxTransform {
        val normRot = ((rotationDeg % 360) + 360) % 360
        val transform = ensureCoordinateMaps(
            srcWidth = srcWidth,
            srcHeight = srcHeight,
            yRowStride = yRowStride,
            uvRowStride = uvRowStride,
            uvPixelStride = uvPixelStride,
            rotationDeg = normRot,
            targetAspectRatio = targetAspectRatio,
            updateStrides = true
        )

        val padX = transform.padX
        val padY = transform.padY
        val activeEndX = padX + transform.scaledWidth
        val activeEndY = padY + transform.scaledHeight
        val leftPadLen = padX * 3
        val rightPadLen = (inputSize - activeEndX) * 3
        val rowSpan = inputSize * 3
        val swapped = normRot == 90 || normRot == 270

        if (inputFormat == TensorInputFormat.FLOAT32) {
            processFloat32(
                yBytes, uBytes, vBytes, yRowStride, uvRowStride, uvPixelStride,
                padY, activeEndY, padX, activeEndX, leftPadLen, rightPadLen, rowSpan, swapped
            )
            outputBuffer.clear()
            val fb = outputBuffer.asFloatBuffer()
            fb.put(heapFloats)
            outputBuffer.position(totalElements * 4)
            outputBuffer.flip()
            return transform
        }

        processBytes(
            yBytes, uBytes, vBytes, yRowStride, uvRowStride, uvPixelStride,
            padY, activeEndY, padX, activeEndX, leftPadLen, rightPadLen, rowSpan, swapped
        )
        outputBuffer.clear()
        outputBuffer.put(heapBytes)
        outputBuffer.flip()
        return transform
    }

    private fun processBytes(
        yBytes: ByteArray,
        uBytes: ByteArray,
        vBytes: ByteArray,
        yRowStride: Int,
        uvRowStride: Int,
        uvPixelStride: Int,
        padY: Int,
        activeEndY: Int,
        padX: Int,
        activeEndX: Int,
        leftPadLen: Int,
        rightPadLen: Int,
        rowSpan: Int,
        swapped: Boolean
    ) {
        val lut = byteLut
        val dst = heapBytes
        val maxYIdx = yBytes.size - 1
        val maxUvIdx = min(uBytes.size, vBytes.size) - 1

        for (dy in 0 until padY) {
            System.arraycopy(padRowBytes, 0, dst, dy * rowSpan, rowSpan)
        }
        for (dy in activeEndY until inputSize) {
            System.arraycopy(padRowBytes, 0, dst, dy * rowSpan, rowSpan)
        }

        if (!swapped) {
            val sxCol = sxCol0or180
            val uvXCol = uvXCol0or180
            val syRow = syRow0or180
            for (dy in padY until activeEndY) {
                val rowStart = dy * rowSpan
                if (leftPadLen > 0) System.arraycopy(padRowBytes, 0, dst, rowStart, leftPadLen)
                if (rightPadLen > 0) System.arraycopy(padRowBytes, 0, dst, rowStart + activeEndX * 3, rightPadLen)

                val sy = syRow[dy]
                val yRowOff = sy * yRowStride
                val uvRowOff = (sy shr 1) * uvRowStride
                var outIdx = rowStart + leftPadLen

                for (dx in padX until activeEndX) {
                    var yIdx = yRowOff + sxCol[dx]
                    if (yIdx > maxYIdx) yIdx = maxYIdx else if (yIdx < 0) yIdx = 0
                    var uvIdx = uvRowOff + uvXCol[dx]
                    if (uvIdx > maxUvIdx) uvIdx = maxUvIdx else if (uvIdx < 0) uvIdx = 0

                    val y = yBytes[yIdx].toInt() and 0xFF
                    val u = (uBytes[uvIdx].toInt() and 0xFF) - 128
                    val v = (vBytes[uvIdx].toInt() and 0xFF) - 128

                    var r = y + ((359 * v) shr 8)
                    var g = y - ((88 * u + 183 * v) shr 8)
                    var b = y + ((454 * u) shr 8)
                    if (r < 0) r = 0 else if (r > 255) r = 255
                    if (g < 0) g = 0 else if (g > 255) g = 255
                    if (b < 0) b = 0 else if (b > 255) b = 255

                    dst[outIdx++] = lut[r]
                    dst[outIdx++] = lut[g]
                    dst[outIdx++] = lut[b]
                }
            }
        } else {
            val sxRow = sxRow90or270
            val yColOff = yColOff90or270
            val uvColOff = uvColOff90or270
            for (dy in padY until activeEndY) {
                val rowStart = dy * rowSpan
                if (leftPadLen > 0) System.arraycopy(padRowBytes, 0, dst, rowStart, leftPadLen)
                if (rightPadLen > 0) System.arraycopy(padRowBytes, 0, dst, rowStart + activeEndX * 3, rightPadLen)

                val sx = sxRow[dy]
                val uvXOff = (sx shr 1) * uvPixelStride
                var outIdx = rowStart + leftPadLen

                for (dx in padX until activeEndX) {
                    var yIdx = yColOff[dx] + sx
                    if (yIdx > maxYIdx) yIdx = maxYIdx else if (yIdx < 0) yIdx = 0
                    var uvIdx = uvColOff[dx] + uvXOff
                    if (uvIdx > maxUvIdx) uvIdx = maxUvIdx else if (uvIdx < 0) uvIdx = 0

                    val y = yBytes[yIdx].toInt() and 0xFF
                    val u = (uBytes[uvIdx].toInt() and 0xFF) - 128
                    val v = (vBytes[uvIdx].toInt() and 0xFF) - 128

                    var r = y + ((359 * v) shr 8)
                    var g = y - ((88 * u + 183 * v) shr 8)
                    var b = y + ((454 * u) shr 8)
                    if (r < 0) r = 0 else if (r > 255) r = 255
                    if (g < 0) g = 0 else if (g > 255) g = 255
                    if (b < 0) b = 0 else if (b > 255) b = 255

                    dst[outIdx++] = lut[r]
                    dst[outIdx++] = lut[g]
                    dst[outIdx++] = lut[b]
                }
            }
        }
    }

    private fun processFloat32(
        yBytes: ByteArray,
        uBytes: ByteArray,
        vBytes: ByteArray,
        yRowStride: Int,
        uvRowStride: Int,
        uvPixelStride: Int,
        padY: Int,
        activeEndY: Int,
        padX: Int,
        activeEndX: Int,
        leftPadLen: Int,
        rightPadLen: Int,
        rowSpan: Int,
        swapped: Boolean
    ) {
        val lut = floatLut
        val dst = heapFloats
        val maxYIdx = yBytes.size - 1
        val maxUvIdx = min(uBytes.size, vBytes.size) - 1

        for (dy in 0 until padY) {
            System.arraycopy(padRowFloats, 0, dst, dy * rowSpan, rowSpan)
        }
        for (dy in activeEndY until inputSize) {
            System.arraycopy(padRowFloats, 0, dst, dy * rowSpan, rowSpan)
        }

        if (!swapped) {
            val sxCol = sxCol0or180
            val uvXCol = uvXCol0or180
            val syRow = syRow0or180
            for (dy in padY until activeEndY) {
                val rowStart = dy * rowSpan
                if (leftPadLen > 0) System.arraycopy(padRowFloats, 0, dst, rowStart, leftPadLen)
                if (rightPadLen > 0) System.arraycopy(padRowFloats, 0, dst, rowStart + activeEndX * 3, rightPadLen)

                val sy = syRow[dy]
                val yRowOff = sy * yRowStride
                val uvRowOff = (sy shr 1) * uvRowStride
                var outIdx = rowStart + leftPadLen

                for (dx in padX until activeEndX) {
                    var yIdx = yRowOff + sxCol[dx]
                    if (yIdx > maxYIdx) yIdx = maxYIdx else if (yIdx < 0) yIdx = 0
                    var uvIdx = uvRowOff + uvXCol[dx]
                    if (uvIdx > maxUvIdx) uvIdx = maxUvIdx else if (uvIdx < 0) uvIdx = 0

                    val y = yBytes[yIdx].toInt() and 0xFF
                    val u = (uBytes[uvIdx].toInt() and 0xFF) - 128
                    val v = (vBytes[uvIdx].toInt() and 0xFF) - 128

                    var r = y + ((359 * v) shr 8)
                    var g = y - ((88 * u + 183 * v) shr 8)
                    var b = y + ((454 * u) shr 8)
                    if (r < 0) r = 0 else if (r > 255) r = 255
                    if (g < 0) g = 0 else if (g > 255) g = 255
                    if (b < 0) b = 0 else if (b > 255) b = 255

                    dst[outIdx++] = lut[r]
                    dst[outIdx++] = lut[g]
                    dst[outIdx++] = lut[b]
                }
            }
        } else {
            val sxRow = sxRow90or270
            val yColOff = yColOff90or270
            val uvColOff = uvColOff90or270
            for (dy in padY until activeEndY) {
                val rowStart = dy * rowSpan
                if (leftPadLen > 0) System.arraycopy(padRowFloats, 0, dst, rowStart, leftPadLen)
                if (rightPadLen > 0) System.arraycopy(padRowFloats, 0, dst, rowStart + activeEndX * 3, rightPadLen)

                val sx = sxRow[dy]
                val uvXOff = (sx shr 1) * uvPixelStride
                var outIdx = rowStart + leftPadLen

                for (dx in padX until activeEndX) {
                    var yIdx = yColOff[dx] + sx
                    if (yIdx > maxYIdx) yIdx = maxYIdx else if (yIdx < 0) yIdx = 0
                    var uvIdx = uvColOff[dx] + uvXOff
                    if (uvIdx > maxUvIdx) uvIdx = maxUvIdx else if (uvIdx < 0) uvIdx = 0

                    val y = yBytes[yIdx].toInt() and 0xFF
                    val u = (uBytes[uvIdx].toInt() and 0xFF) - 128
                    val v = (vBytes[uvIdx].toInt() and 0xFF) - 128

                    var r = y + ((359 * v) shr 8)
                    var g = y - ((88 * u + 183 * v) shr 8)
                    var b = y + ((454 * u) shr 8)
                    if (r < 0) r = 0 else if (r > 255) r = 255
                    if (g < 0) g = 0 else if (g > 255) g = 255
                    if (b < 0) b = 0 else if (b > 255) b = 255

                    dst[outIdx++] = lut[r]
                    dst[outIdx++] = lut[g]
                    dst[outIdx++] = lut[b]
                }
            }
        }
    }
}
