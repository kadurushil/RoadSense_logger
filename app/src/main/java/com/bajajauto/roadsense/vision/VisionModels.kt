package com.bajajauto.roadsense.vision

import androidx.compose.runtime.Immutable
import com.bajajauto.roadsense.vision.tracking.VisionTrackedObject

enum class VisionDecoderType {
    SSD_POSTPROCESS,
    YOLO_AUTO
}

enum class VisionModelSpec(
    val id: String,
    val assetPath: String,
    val shortLabel: String,
    val displayName: String,
    val inputSize: Int,
    val decoderType: VisionDecoderType
) {
    MOBILENET_SSD(
        id = "mobilenet_ssd",
        assetPath = "models/ssd_mobilenet_v3_int8.tflite",
        shortLabel = "MobileNetV3",
        displayName = "MobileNetV3-SSD INT8",
        inputSize = 320,
        decoderType = VisionDecoderType.SSD_POSTPROCESS
    ),
    MOBILENET_V1_QUANT(
        id = "mobilenet_v1_quant",
        assetPath = "models/ssd_mobilenet_v1_quant.tflite",
        shortLabel = "MobileNetV1",
        displayName = "SSD-MobileNetV1 Quant",
        inputSize = 300,
        decoderType = VisionDecoderType.SSD_POSTPROCESS
    ),
    EFFICIENTDET_LITE0(
        id = "efficientdet_lite0",
        assetPath = "models/efficientdet_lite0_int8.tflite",
        shortLabel = "EffDet-L0",
        displayName = "EfficientDet-Lite0 INT8",
        inputSize = 320,
        decoderType = VisionDecoderType.SSD_POSTPROCESS
    ),
    YOLO26N(
        id = "yolo26n",
        assetPath = "models/yolo26n_int8.tflite",
        shortLabel = "YOLO26n-INT8",
        displayName = "YOLO26n INT8",
        inputSize = 320,
        decoderType = VisionDecoderType.YOLO_AUTO
    ),
    YOLO26N_FP16(
        id = "yolo26n_fp16",
        assetPath = "models/yolo26n_fp16.tflite",
        shortLabel = "YOLO26n-FP16",
        displayName = "YOLO26n FP16",
        inputSize = 320,
        decoderType = VisionDecoderType.YOLO_AUTO
    ),
    YOLOV8N_FP16(
        id = "yolov8n_fp16",
        assetPath = "models/yolov8n_fp16.tflite",
        shortLabel = "YOLOv8n-FP16",
        displayName = "YOLOv8n FP16",
        inputSize = 320,
        decoderType = VisionDecoderType.YOLO_AUTO
    )
}

enum class VisionDelegateMode(
    val id: String,
    val shortLabel: String
) {
    XNNPACK_CPU_4T("xnnpack_4t", "XNNPACK 4T"),
    GPU_DELEGATE_V2("gpu_v2", "GPU v2")
}

enum class VisionThermalMode(
    val targetIntervalMs: Long,
    val label: String
) {
    NOMINAL_10HZ(100L, "10 Hz"),
    THROTTLED_5HZ(200L, "5 Hz THRM"),
    PAUSED_HOT(Long.MAX_VALUE, "PAUSED HOT")
}

enum class VisionInputSource(
    val id: String,
    val shortLabel: String
) {
    LIVE_CAMERA("live", "Live Cam"),
    REPLAY_MP4("mp4", "Replay MP4")
}

enum class VisionExtrinsicsMode(
    val id: String,
    val shortLabel: String
) {
    MOUNTED_CALIBRATED("mounted", "Mounted"),
    HANDHELD_DYNAMIC("handheld", "Handheld")
}

enum class HandheldHeightPreset(
    val shortLabel: String,
    val heightM: Float?
) {
    AUTO("Auto", null),
    SEATED("1.1m", 1.10f),
    CHEST("1.35m", 1.35f),
    EYE("1.6m", 1.60f)
}

val DEFAULT_VISION_MODEL: VisionModelSpec = VisionModelSpec.YOLOV8N_FP16
val DEFAULT_VISION_DELEGATE: VisionDelegateMode = VisionDelegateMode.GPU_DELEGATE_V2
val DEFAULT_VISION_EXTRINSICS_MODE: VisionExtrinsicsMode = VisionExtrinsicsMode.MOUNTED_CALIBRATED
val DEFAULT_HANDHELD_HEIGHT_PRESET: HandheldHeightPreset = HandheldHeightPreset.AUTO
const val DEFAULT_VISION_CONF_THRESHOLD: Float = 0.40f
const val MIN_VISION_CONF_THRESHOLD: Float = 0.15f
const val MAX_VISION_CONF_THRESHOLD: Float = 0.85f

@Immutable
data class VisionDetection(
    val classId: Int,
    val label: String,
    val confidence: Float,
    val left: Float,
    val top: Float,
    val right: Float,
    val bottom: Float
)

@Immutable
data class VisionFrameResult(
    val frameTimestampNs: Long,
    val detections: List<VisionDetection>,
    val preprocessMs: Float,
    val inferMs: Float,
    val postprocessMs: Float,
    val totalMs: Float,
    val effectiveFps: Float,
    val modelSpec: VisionModelSpec,
    val requestedDelegate: VisionDelegateMode,
    val activeDelegateLabel: String,
    val thermalMode: VisionThermalMode,
    val batteryTempC: Float,
    val droppedBusyFrames: Long,
    val tracks: List<VisionTrackedObject> = emptyList(),
    val trackingMs: Float = 0f,
    val imuPitchDeltaDeg: Float = 0f,
    val extrinsicsMode: VisionExtrinsicsMode = DEFAULT_VISION_EXTRINSICS_MODE,
    val estimatedHeightM: Float = 0f,
    val livePitchDeg: Float = 0f,
    val liveRollDeg: Float = 0f,
    val hostCaptureMonoNs: Long = frameTimestampNs
)

@Immutable
data class VisionBenchmarkSnapshot(
    val isRunning: Boolean = false,
    val modelSpec: VisionModelSpec = VisionModelSpec.EFFICIENTDET_LITE0,
    val delegateMode: VisionDelegateMode = VisionDelegateMode.XNNPACK_CPU_4T,
    val activeDelegateLabel: String = "",
    val durationSec: Int = 60,
    val elapsedSec: Int = 0,
    val warmupFramesRemaining: Int = 0,
    val measuredFrames: Int = 0,
    val meanTotalMs: Float = 0f,
    val p95TotalMs: Float = 0f,
    val effectiveFps: Float = 0f,
    val startTempC: Float = 0f,
    val currentTempC: Float = 0f,
    val peakTempC: Float = 0f,
    val deltaTempC: Float = 0f
)

@Immutable
data class VisionBenchmarkResult(
    val timestampIso: String,
    val modelSpec: VisionModelSpec,
    val requestedDelegate: VisionDelegateMode,
    val activeDelegateLabel: String,
    val durationSec: Int,
    val measuredFrames: Int,
    val droppedBusyFrames: Long,
    val meanPreprocessMs: Float,
    val meanInferMs: Float,
    val meanPostprocessMs: Float,
    val meanTotalMs: Float,
    val p50TotalMs: Float,
    val p95TotalMs: Float,
    val maxTotalMs: Float,
    val effectiveFps: Float,
    val avgDetections: Float,
    val startTempC: Float,
    val endTempC: Float,
    val peakTempC: Float,
    val deltaTempC: Float,
    val thermalThrottleEvents: Int,
    val thermalPauseEvents: Int,
    val passLatency30ms: Boolean,
    val passThermal2C: Boolean
) {
    val passedAll: Boolean get() = passLatency30ms && passThermal2C
}

@Immutable
data class VisionUiState(
    val isEnabled: Boolean = false,
    val inputSource: VisionInputSource = VisionInputSource.LIVE_CAMERA,
    val replayVideoAvailable: Boolean = false,
    val replayVideoLabel: String = "bench_road.mp4",
    val selectedModel: VisionModelSpec = DEFAULT_VISION_MODEL,
    val selectedDelegate: VisionDelegateMode = DEFAULT_VISION_DELEGATE,
    val activeDelegateLabel: String = "Idle",
    val confidenceThreshold: Float = DEFAULT_VISION_CONF_THRESHOLD,
    val thermalMode: VisionThermalMode = VisionThermalMode.NOMINAL_10HZ,
    val bypassThermalGuard: Boolean = false,
    val debugLogsEnabled: Boolean = false,
    val batteryTempC: Float = 0f,
    val isLoadingModel: Boolean = false,
    val isRecordingLocked: Boolean = false,
    val isSoftPaused: Boolean = false,
    val softPauseReason: String? = null,
    val isSuiteRunning: Boolean = false,
    val confirmedTrackCount: Int = 0,
    val extrinsicsMode: VisionExtrinsicsMode = DEFAULT_VISION_EXTRINSICS_MODE,
    val handheldHeightPreset: HandheldHeightPreset = DEFAULT_HANDHELD_HEIGHT_PRESET,
    val estimatedHeightM: Float = 1.35f,
    val livePitchDeg: Float = 0f,
    val liveRollDeg: Float = 0f,
    val suiteStatusText: String? = null,
    val errorMessage: String? = null,
    val benchmarkSnapshot: VisionBenchmarkSnapshot = VisionBenchmarkSnapshot(),
    val completedRuns: List<VisionBenchmarkResult> = emptyList(),
    val csvReportPath: String? = null
)

/**
 * Pure Kotlin pause-state evaluator shared between [VisionPipelineController] and JVM unit tests.
 */
object VisionPauseEvaluator {
    fun evaluatePauseReason(
        isEnabled: Boolean,
        isRecordingLocked: Boolean,
        thermalMode: VisionThermalMode,
        inputSource: VisionInputSource,
        isCameraViewportVisible: Boolean,
        isVisionTabVisible: Boolean,
        isSuiteRunning: Boolean
    ): String? = when {
        isRecordingLocked -> "Disabled during recording"
        !isEnabled -> null
        thermalMode == VisionThermalMode.PAUSED_HOT -> "Thermal >= 43°C"
        isSuiteRunning -> null
        inputSource == VisionInputSource.REPLAY_MP4 && !isVisionTabVisible -> "Off Vision tab"
        inputSource == VisionInputSource.LIVE_CAMERA && !isCameraViewportVisible -> "Off-camera tab"
        else -> null
    }
}
