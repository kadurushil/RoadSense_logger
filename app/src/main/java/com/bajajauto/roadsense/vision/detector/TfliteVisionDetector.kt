package com.bajajauto.roadsense.vision.detector

import android.content.Context
import com.bajajauto.roadsense.logging.AppLogger
import com.bajajauto.roadsense.vision.VisionDecoderType
import com.bajajauto.roadsense.vision.VisionDelegateMode
import com.bajajauto.roadsense.vision.VisionModelSpec
import com.bajajauto.roadsense.vision.preprocess.TensorInputFormat
import com.bajajauto.roadsense.vision.preprocess.YuvFrameScratchBuffer
import com.bajajauto.roadsense.vision.preprocess.YuvLetterboxPreprocessor
import org.tensorflow.lite.DataType
import org.tensorflow.lite.Interpreter
import org.tensorflow.lite.gpu.CompatibilityList
import org.tensorflow.lite.gpu.GpuDelegate
import org.tensorflow.lite.gpu.GpuDelegateFactory
import java.io.File
import java.io.FileInputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.MappedByteBuffer
import java.nio.channels.FileChannel

/**
 * LiteRT / TFLite [VisionDetector] supporting hot-swapped `.tflite` models from `assets/models/`
 * and explicit XNNPACK 4-thread CPU vs GPU Delegate v2 execution without silent fallbacks.
 */
class TfliteVisionDetector(
    private val context: Context,
    override val modelSpec: VisionModelSpec,
    override val requestedDelegate: VisionDelegateMode
) : VisionDetector {

    companion object {
        private const val TAG = "TfliteVisionDetector"
    }

    private var interpreter: Interpreter? = null
    private var gpuDelegate: GpuDelegate? = null
    private var mappedModel: MappedByteBuffer? = null
    private lateinit var preprocessor: YuvLetterboxPreprocessor
    private val yoloDecoder = YoloOutputDecoder()

    override var activeDelegateLabel: String = requestedDelegate.shortLabel
        private set

    // Pre-allocated output maps and buffers
    private val outputsMap = HashMap<Int, Any>(4)
    private var ssdBoxesIdx = -1
    private var ssdClassesIdx = -1
    private var ssdScoresIdx = -1
    private var ssdCountIdx = -1
    private var ssdBoxesOut: Array<Array<FloatArray>>? = null
    private var ssdClassesOut: Array<FloatArray>? = null
    private var ssdScoresOut: Array<FloatArray>? = null
    private var ssdCountOut: FloatArray? = null
    private var ssdOneBasedOffset = false

    private var yoloEndToEnd = true
    private var yoloRows = 300
    private var yoloCols = 6
    private var yoloOutDataType = DataType.FLOAT32
    private var yoloOutScale = 1.0f
    private var yoloOutZeroPoint = 0
    private var yoloByteBuffer: ByteBuffer? = null
    private var yoloFloatScratch: Array<FloatArray>? = null
    private var yoloFloatOutput3D: Array<Array<FloatArray>>? = null

    override fun load() {
        close()
        val buffer = loadMappedModel(modelSpec.assetPath)
        mappedModel = buffer

        val interp = createInterpreterWithDelegate(buffer)
        interpreter = interp

        val inTensor = interp.getInputTensor(0)
        val inShape = inTensor.shape() // [1, H, W, 3]
        val inSize = if (inShape.size >= 3) inShape[1] else modelSpec.inputSize
        val inDataType = inTensor.dataType()
        val inQuant = inTensor.quantizationParams()
        val inFormat = when (inDataType) {
            DataType.UINT8 -> TensorInputFormat.UINT8
            DataType.INT8 -> TensorInputFormat.INT8
            else -> TensorInputFormat.FLOAT32
        }

        preprocessor = YuvLetterboxPreprocessor(
            inputSize = inSize,
            inputFormat = inFormat,
            quantScale = inQuant.scale,
            quantZeroPoint = inQuant.zeroPoint
        )

        allocateOutputBuffers(interp)
        AppLogger.i(
            TAG,
            "Loaded ${modelSpec.displayName} | in=${inShape.contentToString()} $inDataType (q=${inQuant.scale}/${inQuant.zeroPoint}) | delegate=$activeDelegateLabel"
        )
    }

    private fun createInterpreterWithDelegate(modelBuffer: MappedByteBuffer): Interpreter {
        if (requestedDelegate == VisionDelegateMode.GPU_DELEGATE_V2) {
            var delegate: GpuDelegate? = null
            try {
                return CompatibilityList().use { compatList ->
                    val cacheDir = File(context.codeCacheDir, "vision_gpu_cache").apply { mkdirs() }
                    val gpuOpts = compatList.bestOptionsForThisDevice.apply {
                        setQuantizedModelsAllowed(true)
                        setInferencePreference(
                            GpuDelegateFactory.Options.INFERENCE_PREFERENCE_SUSTAINED_SPEED
                        )
                        setSerializationParams(
                            cacheDir.absolutePath,
                            "${modelSpec.id}_${requestedDelegate.id}"
                        )
                    }
                    delegate = GpuDelegate(gpuOpts)
                    val opts = Interpreter.Options().apply {
                        addDelegate(delegate)
                    }
                    val interp = Interpreter(modelBuffer, opts)
                    gpuDelegate = delegate
                    val supported = compatList.isDelegateSupportedOnThisDevice
                    activeDelegateLabel = if (supported) "GPU v2" else "GPU v2 (Unlisted)"
                    AppLogger.i(
                        TAG,
                        "GPU Delegate configured | req=${requestedDelegate.id} | supported=$supported | " +
                            "precisionLoss=${gpuOpts.isPrecisionLossAllowed} | quantAllowed=${gpuOpts.areQuantizedModelsAllowed()} | " +
                            "pref=${gpuOpts.inferencePreference}"
                    )
                    interp
                }
            } catch (t: Throwable) {
                AppLogger.w(
                    TAG,
                    "GPU Delegate failed for ${modelSpec.shortLabel}; falling back to XNNPACK 4T: ${t.message}"
                )
                try {
                    delegate?.close()
                } catch (_: Exception) {}
                gpuDelegate = null
                val fallbackOpts = Interpreter.Options().apply {
                    setNumThreads(4)
                    setUseXNNPACK(true)
                }
                activeDelegateLabel = "GPU Fallback -> XNNPACK 4T"
                return Interpreter(modelBuffer, fallbackOpts)
            }
        }

        val xnnOpts = Interpreter.Options().apply {
            setNumThreads(4)
            setUseXNNPACK(true)
        }
        activeDelegateLabel = "XNNPACK 4T"
        return Interpreter(modelBuffer, xnnOpts)
    }

    private fun allocateOutputBuffers(interp: Interpreter) {
        outputsMap.clear()
        val outCount = interp.outputTensorCount

        if (modelSpec.decoderType == VisionDecoderType.SSD_POSTPROCESS) {
            ssdBoxesIdx = -1
            ssdClassesIdx = -1
            ssdScoresIdx = -1
            ssdCountIdx = -1
            val candidates2D = ArrayList<Pair<Int, Int>>(2) // (index, N)

            for (i in 0 until outCount) {
                val t = interp.getOutputTensor(i)
                val shape = t.shape()
                val name = t.name().lowercase()
                AppLogger.d(TAG, "SSD output[$i] name=${t.name()} shape=${shape.contentToString()} dtype=${t.dataType()}")
                when {
                    shape.size == 3 && shape[2] == 4 -> {
                        ssdBoxesIdx = i
                        val arr = Array(1) { Array(shape[1]) { FloatArray(4) } }
                        ssdBoxesOut = arr
                        outputsMap[i] = arr
                    }
                    shape.size == 1 && shape[0] == 1 -> {
                        ssdCountIdx = i
                        val arr = FloatArray(1)
                        ssdCountOut = arr
                        outputsMap[i] = arr
                    }
                    shape.size == 2 && shape[0] == 1 -> {
                        candidates2D.add(i to shape[1])
                        when {
                            "score" in name -> ssdScoresIdx = i
                            "class" in name || "categor" in name -> ssdClassesIdx = i
                            "tflite_detection_postprocess:1" in name -> ssdClassesIdx = i
                            "tflite_detection_postprocess:2" in name -> ssdScoresIdx = i
                            "statefulpartitionedcall:1" in name -> ssdScoresIdx = i
                            "statefulpartitionedcall:2" in name -> ssdClassesIdx = i
                        }
                    }
                }
            }

            // Resolve remaining [1, N] tensors if names were stripped/ambiguous
            if (candidates2D.size >= 2) {
                if (ssdClassesIdx == -1 && ssdScoresIdx != -1) {
                    ssdClassesIdx = candidates2D.first { it.first != ssdScoresIdx }.first
                } else if (ssdScoresIdx == -1 && ssdClassesIdx != -1) {
                    ssdScoresIdx = candidates2D.first { it.first != ssdClassesIdx }.first
                } else if (ssdClassesIdx == -1 && ssdScoresIdx == -1) {
                    ssdClassesIdx = candidates2D[0].first
                    ssdScoresIdx = candidates2D[1].first
                }
            }

            if (ssdClassesIdx >= 0) {
                val n = interp.getOutputTensor(ssdClassesIdx).shape()[1]
                val arr = Array(1) { FloatArray(n) }
                ssdClassesOut = arr
                outputsMap[ssdClassesIdx] = arr
            }
            if (ssdScoresIdx >= 0) {
                val n = interp.getOutputTensor(ssdScoresIdx).shape()[1]
                val arr = Array(1) { FloatArray(n) }
                ssdScoresOut = arr
                outputsMap[ssdScoresIdx] = arr
            }

            // Classic TF Zoo SSD-MobileNet v1/v3 uses 0-indexed COCO into a 90-class labelmap where
            // 0=person, 1=bicycle, 2=car, 3=motorcycle, 5=bus, 7=truck (same numeric IDs as 0-based!).
            // Keep false unless manifest specifies 1-based offset.
            ssdOneBasedOffset = false
            return
        }

        // YOLO_AUTO: Inspect output tensor 0
        val outTensor = interp.getOutputTensor(0)
        val shape = outTensor.shape()
        val dtype = outTensor.dataType()
        val q = outTensor.quantizationParams()
        yoloOutDataType = dtype
        yoloOutScale = if (q.scale > 0f) q.scale else 1.0f
        yoloOutZeroPoint = q.zeroPoint

        AppLogger.d(
            TAG,
            "YOLO output[0] name=${outTensor.name()} shape=${shape.contentToString()} dtype=$dtype q=(${q.scale}, ${q.zeroPoint})"
        )

        if (shape.size == 3 && shape[2] == 6) {
            yoloEndToEnd = true
            yoloRows = shape[1]
            yoloCols = 6
        } else if (shape.size == 3) {
            yoloEndToEnd = false
            yoloRows = shape[1]
            yoloCols = shape[2]
        } else {
            throw IllegalStateException("Unsupported YOLO output shape: ${shape.contentToString()}")
        }

        if (dtype == DataType.FLOAT32) {
            val arr = Array(1) { Array(yoloRows) { FloatArray(yoloCols) } }
            yoloFloatOutput3D = arr
            outputsMap[0] = arr
        } else {
            val byteSize = yoloRows * yoloCols
            val bb = ByteBuffer.allocateDirect(byteSize).order(ByteOrder.nativeOrder())
            yoloByteBuffer = bb
            yoloFloatScratch = Array(yoloRows) { FloatArray(yoloCols) }
            outputsMap[0] = bb
        }
    }

    override fun detect(scratch: YuvFrameScratchBuffer, confidenceThreshold: Float): DetectorInferenceOutput {
        val interp = interpreter ?: throw IllegalStateException("VisionDetector not loaded")

        val t0 = System.nanoTime()
        val transform = preprocessor.process(scratch)
        val t1 = System.nanoTime()

        interp.runForMultipleInputsOutputs(arrayOf(preprocessor.outputBuffer), outputsMap)
        val t2 = System.nanoTime()

        val detections = when (modelSpec.decoderType) {
            VisionDecoderType.SSD_POSTPROCESS -> {
                val boxes = ssdBoxesOut?.get(0) ?: emptyArray()
                val classes = ssdClassesOut?.get(0) ?: FloatArray(0)
                val scores = ssdScoresOut?.get(0) ?: FloatArray(0)
                val count = ssdCountOut?.get(0)?.toInt() ?: boxes.size
                // Guard against swapped classes/scores if tensor names were stripped:
                // scores are always in [0, 1] and monotonically non-increasing from NMS.
                var resolvedClasses = classes
                var resolvedScores = scores
                if (count > 0 && scores.isNotEmpty() && classes.isNotEmpty()) {
                    var maxScore = 0f
                    var maxClass = 0f
                    var scoresDescending = true
                    var prevScore = Float.MAX_VALUE
                    val checkN = minOf(count, scores.size, classes.size)
                    for (idx in 0 until checkN) {
                        val s = scores[idx]
                        val c = classes[idx]
                        if (s > maxScore) maxScore = s
                        if (c > maxClass) maxClass = c
                        if (s > prevScore + 1e-4f) scoresDescending = false
                        prevScore = s
                    }
                    if ((maxScore > 1.05f && maxClass <= 1.05f) || (!scoresDescending && maxClass <= 1.05f)) {
                        resolvedClasses = scores
                        resolvedScores = classes
                    }
                }
                SsdOutputDecoder.decode(
                    boxes = boxes,
                    classes = resolvedClasses,
                    scores = resolvedScores,
                    count = count,
                    confidenceThreshold = confidenceThreshold,
                    transform = transform,
                    oneBasedClassOffset = ssdOneBasedOffset
                )
            }
            VisionDecoderType.YOLO_AUTO -> {
                val rows: Array<FloatArray> = if (yoloOutDataType == DataType.FLOAT32) {
                    yoloFloatOutput3D!![0]
                } else {
                    dequantizeYoloBuffer()
                }
                if (yoloEndToEnd) {
                    yoloDecoder.decodeEndToEnd(rows, confidenceThreshold, transform)
                } else {
                    yoloDecoder.decodeRaw84xN(rows, confidenceThreshold, transform)
                }
            }
        }
        val t3 = System.nanoTime()

        val preMs = (t1 - t0) / 1_000_000f
        val infMs = (t2 - t1) / 1_000_000f
        val postMs = (t3 - t2) / 1_000_000f
        val totalMs = (t3 - t0) / 1_000_000f

        return DetectorInferenceOutput(
            detections = detections,
            preprocessMs = preMs,
            inferMs = infMs,
            postprocessMs = postMs,
            totalMs = totalMs,
            activeDelegateLabel = activeDelegateLabel
        )
    }

    private fun dequantizeYoloBuffer(): Array<FloatArray> {
        val bb = yoloByteBuffer!!
        val scratch = yoloFloatScratch!!
        bb.rewind()
        val isUint8 = yoloOutDataType == DataType.UINT8
        val scale = yoloOutScale
        val zp = yoloOutZeroPoint
        for (r in 0 until yoloRows) {
            val row = scratch[r]
            for (c in 0 until yoloCols) {
                val rawByte = bb.get()
                val q = if (isUint8) (rawByte.toInt() and 0xFF) else rawByte.toInt()
                row[c] = (q - zp) * scale
            }
        }
        return scratch
    }

    private fun loadMappedModel(assetPath: String): MappedByteBuffer {
        context.assets.openFd(assetPath).use { afd ->
            FileInputStream(afd.fileDescriptor).use { fis ->
                return fis.channel.map(FileChannel.MapMode.READ_ONLY, afd.startOffset, afd.length)
            }
        }
    }

    override fun close() {
        try {
            interpreter?.close()
        } catch (_: Exception) {}
        interpreter = null
        try {
            gpuDelegate?.close()
        } catch (_: Exception) {}
        gpuDelegate = null
        mappedModel = null
        outputsMap.clear()
        ssdBoxesOut = null
        ssdClassesOut = null
        ssdScoresOut = null
        ssdCountOut = null
        yoloByteBuffer = null
        yoloFloatScratch = null
        yoloFloatOutput3D = null
    }
}
