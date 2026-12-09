package com.bajajauto.roadsense.vision

import android.content.Context
import android.graphics.Bitmap
import android.os.Handler
import android.os.HandlerThread
import android.os.Process
import android.os.SystemClock
import com.bajajauto.roadsense.camera.CameraEngine
import com.bajajauto.roadsense.diagnostics.ThermalSeverity
import com.bajajauto.roadsense.fusion.engine.CameraIntrinsics
import com.bajajauto.roadsense.fusion.engine.PrecomputedIpmTransform
import com.bajajauto.roadsense.fusion.model.CalibrationParameters
import com.bajajauto.roadsense.logging.AppLogger
import com.bajajauto.roadsense.storage.AppPreferences
import com.bajajauto.roadsense.vision.benchmark.VisionBenchmarkRunner
import com.bajajauto.roadsense.vision.detector.TfliteVisionDetector
import com.bajajauto.roadsense.vision.detector.VisionDetector
import com.bajajauto.roadsense.vision.preprocess.YuvFrameScratchBuffer
import com.bajajauto.roadsense.vision.tracking.VisionTrackManager
import com.bajajauto.roadsense.vision.tracking.VisionTrackStatus
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import java.io.File
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Orchestrates the Phase 0 Vision inference & benchmark pipeline across either:
 * - Live Camera2 YUV_420_888 tap ([VisionFrameTap]), or
 * - Deterministic MP4 hardware decode replay ([VisionVideoReplaySource]).
 */
class VisionPipelineController(
    private val context: Context,
    private val cameraEngine: CameraEngine,
    private val appPreferences: AppPreferences? = null,
    private val calibrationProvider: () -> CalibrationParameters = { CalibrationParameters() },
    private val intrinsicsProvider: () -> CameraIntrinsics? = { null },
    private val imuPitchDeltaProvider: () -> Float = { 0f }
) {
    companion object {
        private const val TAG = "VisionPipeline"
        private const val RECORDING_LOCK_MSG = "AI Vision disabled during active recording"
        private const val HEALTH_LOG_INTERVAL_NS = 10_000_000_000L
        private val TOP3_SUITE = listOf(
            VisionModelSpec.YOLOV8N_FP16 to VisionDelegateMode.GPU_DELEGATE_V2,
            VisionModelSpec.YOLOV8N_FP16 to VisionDelegateMode.XNNPACK_CPU_4T,
            VisionModelSpec.MOBILENET_SSD to VisionDelegateMode.XNNPACK_CPU_4T
        )
    }

    private val replayVideoFile: File by lazy {
        val baseDir = context.getExternalFilesDir(null) ?: context.filesDir
        File(File(baseDir, "vision_bench"), "bench_road.mp4")
    }

    private val initialModel = appPreferences?.visionModelSpec ?: DEFAULT_VISION_MODEL
    private val initialDelegate = appPreferences?.visionDelegateMode ?: DEFAULT_VISION_DELEGATE
    private val initialConfidence = appPreferences?.visionConfidenceThreshold ?: DEFAULT_VISION_CONF_THRESHOLD

    private val _uiState = MutableStateFlow(
        VisionUiState(
            replayVideoAvailable = replayVideoFile.exists(),
            replayVideoLabel = replayVideoFile.name,
            selectedModel = initialModel,
            selectedDelegate = initialDelegate,
            confidenceThreshold = initialConfidence
        )
    )
    val uiState: StateFlow<VisionUiState> = _uiState.asStateFlow()

    private val _latestResult = MutableStateFlow<VisionFrameResult?>(null)
    val latestResult: StateFlow<VisionFrameResult?> = _latestResult.asStateFlow()

    private val _replayPreviewBitmap = MutableStateFlow<Bitmap?>(null)
    val replayPreviewBitmap: StateFlow<Bitmap?> = _replayPreviewBitmap.asStateFlow()

    private val lifecycleLock = Any()
    private val benchmarkRunner = VisionBenchmarkRunner()
    private val trackManager = VisionTrackManager()

    private var inferThread: HandlerThread? = null
    private var inferHandler: Handler? = null
    private var frameTap: VisionFrameTap? = null
    private var videoReplaySource: VisionVideoReplaySource? = null
    private var detector: VisionDetector? = null

    @Volatile
    private var currentThermalSeverity = ThermalSeverity.NOMINAL
    @Volatile
    private var currentBatteryTempC = 0f
    @Volatile
    private var currentThermalMode = VisionThermalMode.NOMINAL_10HZ
    @Volatile
    private var bypassThermalGuard = false
    @Volatile
    private var debugLogsEnabled = false
    @Volatile
    private var confidenceThreshold = initialConfidence
    @Volatile
    private var isRecordingLocked = false
    @Volatile
    private var isCameraViewportVisible = true
    @Volatile
    private var isVisionTabVisible = false

    private var fpsWindowStartNs = 0L
    private var fpsWindowFrames = 0
    private var currentFps = 0f
    private var lastBenchSnapshotEmitNs = 0L
    private var lastHealthLogNs = 0L

    private val suiteCancelled = AtomicBoolean(false)
    private var suiteThread: Thread? = null

    private val csvOutputFile: File by lazy {
        val baseDir = context.getExternalFilesDir(null) ?: context.filesDir
        File(File(baseDir, "app_logs"), "vision_benchmark_results.csv")
    }

    init {
        cameraEngine.onVisionSurfaceRejectedListener = { reason ->
            AppLogger.w(TAG, "Disabling Vision due to Camera2 surface rejection: $reason")
            stopPipeline()
            _uiState.update { it.copy(errorMessage = reason) }
        }
    }

    fun refreshReplayAvailability() {
        val exists = replayVideoFile.exists() && replayVideoFile.length() > 0L
        if (_uiState.value.replayVideoAvailable != exists) {
            _uiState.update { it.copy(replayVideoAvailable = exists) }
        }
    }

    fun toggleEnabled() {
        setEnabled(!_uiState.value.isEnabled)
    }

    fun setEnabled(enabled: Boolean) {
        if (enabled && (isRecordingLocked || cameraEngine.isVideoRecordingActive)) {
            _uiState.update { it.copy(isRecordingLocked = true, errorMessage = RECORDING_LOCK_MSG) }
            return
        }
        if (enabled) {
            startPipeline()
        } else {
            stopSuite()
            stopPipeline()
        }
    }

    fun onRecordingStateChanged(locked: Boolean) {
        if (locked) {
            val wasLocked = isRecordingLocked
            isRecordingLocked = true
            if (!wasLocked || _uiState.value.isEnabled || _uiState.value.isSuiteRunning) {
                AppLogger.i(TAG, "Recording active/pending — locking AI Vision OFF")
            }
            stopSuite()
            stopPipeline()
            _uiState.update {
                it.copy(
                    isEnabled = false,
                    isRecordingLocked = true,
                    isSoftPaused = false,
                    softPauseReason = null,
                    errorMessage = null
                )
            }
        } else {
            if (!isRecordingLocked) return
            isRecordingLocked = false
            AppLogger.i(TAG, "Recording stopped — AI Vision controls unlocked (staying OFF)")
            _uiState.update {
                val clearErr = if (it.errorMessage == RECORDING_LOCK_MSG) null else it.errorMessage
                it.copy(
                    isRecordingLocked = false,
                    errorMessage = clearErr
                )
            }
        }
    }

    fun onCameraViewportActiveChanged(cameraViewportVisible: Boolean, visionTabVisible: Boolean = isVisionTabVisible) {
        if (isCameraViewportVisible == cameraViewportVisible && isVisionTabVisible == visionTabVisible) return
        isCameraViewportVisible = cameraViewportVisible
        isVisionTabVisible = visionTabVisible
        syncPauseUiState()
    }

    fun onCameraLensChanged() {
        val state = _uiState.value
        if (!state.isEnabled || isRecordingLocked || state.inputSource != VisionInputSource.LIVE_CAMERA) return
        AppLogger.i(TAG, "Camera lens changed while AI Vision active — reconfiguring VisionFrameTap")
        stopPipeline()
        startPipeline()
    }

    fun selectInputSource(source: VisionInputSource) {
        if (isRecordingLocked || cameraEngine.isVideoRecordingActive) return
        if (_uiState.value.inputSource == source) return
        if (source == VisionInputSource.REPLAY_MP4 && !replayVideoFile.exists()) {
            _uiState.update { it.copy(errorMessage = "Missing replay MP4: ${replayVideoFile.absolutePath}") }
            return
        }
        val wasEnabled = _uiState.value.isEnabled
        if (_uiState.value.benchmarkSnapshot.isRunning) {
            stopBenchmark()
        }
        if (wasEnabled) {
            stopPipeline()
        }
        _uiState.update { it.copy(inputSource = source, errorMessage = null) }
        syncPauseUiState()
        if (wasEnabled) {
            startPipeline()
        }
    }

    fun selectModel(model: VisionModelSpec) {
        if (isRecordingLocked || cameraEngine.isVideoRecordingActive) return
        val prev = _uiState.value.selectedModel
        if (prev == model) return
        if (_uiState.value.benchmarkSnapshot.isRunning) {
            stopBenchmark()
        }
        appPreferences?.visionModelSpec = model
        _uiState.update { it.copy(selectedModel = model, errorMessage = null) }
        if (_uiState.value.isEnabled) {
            reloadDetectorAsync()
        }
    }

    fun selectDelegate(delegate: VisionDelegateMode) {
        if (isRecordingLocked || cameraEngine.isVideoRecordingActive) return
        val prev = _uiState.value.selectedDelegate
        if (prev == delegate) return
        if (_uiState.value.benchmarkSnapshot.isRunning) {
            stopBenchmark()
        }
        appPreferences?.visionDelegateMode = delegate
        _uiState.update { it.copy(selectedDelegate = delegate, errorMessage = null) }
        if (_uiState.value.isEnabled) {
            reloadDetectorAsync()
        }
    }

    fun setConfidenceThreshold(threshold: Float) {
        if (isRecordingLocked || cameraEngine.isVideoRecordingActive) return
        val clamped = threshold.coerceIn(MIN_VISION_CONF_THRESHOLD, MAX_VISION_CONF_THRESHOLD)
        confidenceThreshold = clamped
        appPreferences?.visionConfidenceThreshold = clamped
        _uiState.update { it.copy(confidenceThreshold = clamped) }
    }

    fun setBypassThermalGuard(bypass: Boolean) {
        if (bypassThermalGuard == bypass) return
        bypassThermalGuard = bypass
        val nextMode = if (bypass) {
            VisionThermalMode.NOMINAL_10HZ
        } else {
            VisionThermalGuard.evaluate(currentThermalSeverity, currentBatteryTempC)
        }
        currentThermalMode = nextMode
        AppLogger.i(TAG, "Thermal guard bypass set to $bypass (mode=$nextMode, temp=${currentBatteryTempC}C)")
        _uiState.update {
            it.copy(
                bypassThermalGuard = bypass,
                thermalMode = nextMode
            )
        }
    }

    fun setVisionDebugLogsEnabled(enabled: Boolean) {
        if (debugLogsEnabled == enabled) return
        debugLogsEnabled = enabled
        AppLogger.i(TAG, "Vision debug trace logs set to $enabled")
        _uiState.update { it.copy(debugLogsEnabled = enabled) }
    }

    fun updateThermalState(severity: ThermalSeverity, batteryTempC: Float) {
        currentThermalSeverity = severity
        if (batteryTempC > 0f) {
            currentBatteryTempC = batteryTempC
        }
        val prevMode = currentThermalMode
        val nextMode = if (bypassThermalGuard) {
            VisionThermalMode.NOMINAL_10HZ
        } else {
            VisionThermalGuard.evaluate(severity, currentBatteryTempC)
        }
        val tempChanged = kotlin.math.abs(_uiState.value.batteryTempC - currentBatteryTempC) >= 0.05f
        if (nextMode == prevMode && !tempChanged) return
        currentThermalMode = nextMode

        if (nextMode != prevMode) {
            AppLogger.i(
                TAG,
                "Thermal mode transition: $prevMode -> $nextMode (severity=$severity, temp=${currentBatteryTempC}C)"
            )
            benchmarkRunner.recordThermalState(
                tempC = currentBatteryTempC,
                throttled = nextMode == VisionThermalMode.THROTTLED_5HZ,
                paused = nextMode == VisionThermalMode.PAUSED_HOT
            )
        } else {
            benchmarkRunner.recordThermalState(currentBatteryTempC, throttled = false, paused = false)
        }

        _uiState.update {
            it.copy(
                thermalMode = nextMode,
                batteryTempC = currentBatteryTempC
            )
        }
        syncPauseUiState()
    }

    fun startBenchmark(durationSec: Int) {
        if (isRecordingLocked || cameraEngine.isVideoRecordingActive) {
            _uiState.update { it.copy(isRecordingLocked = true, errorMessage = RECORDING_LOCK_MSG) }
            return
        }
        if (!_uiState.value.isEnabled) {
            startPipeline()
        }
        val state = _uiState.value
        val nowNs = SystemClock.elapsedRealtimeNanos()
        val dropped = activeDroppedBusy()
        benchmarkRunner.start(
            modelSpec = state.selectedModel,
            delegateMode = state.selectedDelegate,
            durationSec = durationSec,
            startTempC = currentBatteryTempC,
            startDroppedBusy = dropped,
            nowMonoNs = nowNs
        )
        lastBenchSnapshotEmitNs = nowNs
        _uiState.update {
            it.copy(
                benchmarkSnapshot = benchmarkRunner.snapshot(nowNs),
                errorMessage = null
            )
        }
        AppLogger.i(
            "VisionBenchmark",
            "BENCH_START | src=${state.inputSource.id} | model=${state.selectedModel.id} | delegate=${state.selectedDelegate.id} | duration=${durationSec}s | startTemp=${currentBatteryTempC}C"
        )
    }

    fun stopBenchmark() {
        val result = synchronized(lifecycleLock) {
            benchmarkRunner.finish(SystemClock.elapsedRealtimeNanos())
        }
        if (result != null) {
            finalizeBenchmarkResult(result, reason = "stopped_by_user")
        } else {
            _uiState.update { it.copy(benchmarkSnapshot = VisionBenchmarkSnapshot()) }
        }
    }

    fun startTop3Suite(durationSec: Int = 300, cooldownSec: Int = 30, useMp4: Boolean = true) {
        if (isRecordingLocked || cameraEngine.isVideoRecordingActive) {
            _uiState.update { it.copy(isRecordingLocked = true, errorMessage = RECORDING_LOCK_MSG) }
            return
        }
        if (_uiState.value.isSuiteRunning) return
        if (useMp4 && !replayVideoFile.exists()) {
            _uiState.update { it.copy(errorMessage = "Missing replay MP4: ${replayVideoFile.absolutePath}") }
            return
        }

        suiteCancelled.set(false)
        if (useMp4 && _uiState.value.inputSource != VisionInputSource.REPLAY_MP4) {
            selectInputSource(VisionInputSource.REPLAY_MP4)
        } else if (!useMp4 && _uiState.value.inputSource != VisionInputSource.LIVE_CAMERA) {
            selectInputSource(VisionInputSource.LIVE_CAMERA)
        }

        _uiState.update {
            it.copy(
                isSuiteRunning = true,
                suiteStatusText = "Suite starting (${TOP3_SUITE.size}x${durationSec}s)...",
                errorMessage = null
            )
        }

        suiteThread = Thread({
            val suiteResults = ArrayList<VisionBenchmarkResult>(TOP3_SUITE.size)
            try {
                for ((idx, pair) in TOP3_SUITE.withIndex()) {
                    if (suiteCancelled.get()) break
                    val (model, delegate) = pair
                    val label = "${idx + 1}/${TOP3_SUITE.size}: ${model.shortLabel} (${delegate.shortLabel})"
                    AppLogger.i("VisionBenchmark", "SUITE_STEP_START | $label | duration=${durationSec}s | temp=${currentBatteryTempC}C")

                    _uiState.update {
                        it.copy(
                            selectedModel = model,
                            selectedDelegate = delegate,
                            suiteStatusText = "Suite $label"
                        )
                    }

                    if (!_uiState.value.isEnabled) {
                        startPipeline()
                    } else {
                        reloadDetectorAsync()
                    }

                    // Wait up to 8s for detector load
                    val loadDeadline = SystemClock.elapsedRealtime() + 8000L
                    while (!suiteCancelled.get() && _uiState.value.isLoadingModel && SystemClock.elapsedRealtime() < loadDeadline) {
                        Thread.sleep(100)
                    }
                    if (suiteCancelled.get() || _uiState.value.errorMessage != null) break

                    val prevHead = _uiState.value.completedRuns.firstOrNull()
                    startBenchmark(durationSec)

                    while (!suiteCancelled.get() && _uiState.value.benchmarkSnapshot.isRunning) {
                        Thread.sleep(500)
                    }

                    val latestRun = _uiState.value.completedRuns.firstOrNull()
                    if (latestRun != null && latestRun !== prevHead) {
                        suiteResults.add(latestRun)
                    }

                    if (!suiteCancelled.get() && idx < TOP3_SUITE.lastIndex && cooldownSec > 0) {
                        stopPipeline()
                        for (rem in cooldownSec downTo 1) {
                            if (suiteCancelled.get()) break
                            _uiState.update {
                                it.copy(suiteStatusText = "Cooldown ${rem}s -> ${idx + 2}/${TOP3_SUITE.size}")
                            }
                            if (rem == cooldownSec || rem % 10 == 0) {
                                AppLogger.i(
                                    "VisionBenchmark",
                                    "SUITE_COOLDOWN | remaining=${rem}s | temp=${currentBatteryTempC}C"
                                )
                            }
                            Thread.sleep(1000)
                        }
                    }
                }

                if (!suiteCancelled.get()) {
                    stopPipeline()
                    val summary = suiteResults.joinToString(" || ") { r ->
                        String.format(
                            Locale.US,
                            "%s(%s):mean=%.1fms,p95=%.1fms,fps=%.1f,dets=%.2f,dT=%.2fC",
                            r.modelSpec.id,
                            r.activeDelegateLabel,
                            r.meanTotalMs,
                            r.p95TotalMs,
                            r.effectiveFps,
                            r.avgDetections,
                            r.deltaTempC
                        )
                    }
                    AppLogger.i("VisionBenchmark", "SUITE_COMPLETE | runs=${suiteResults.size} | $summary")
                    _uiState.update {
                        it.copy(
                            isSuiteRunning = false,
                            suiteStatusText = "Suite Complete (${suiteResults.size}/${TOP3_SUITE.size})"
                        )
                    }
                }
            } catch (_: InterruptedException) {
            } catch (e: Exception) {
                AppLogger.e(TAG, "Suite runner error: ${e.message}", e)
                _uiState.update {
                    it.copy(
                        isSuiteRunning = false,
                        suiteStatusText = "Suite Error",
                        errorMessage = "Suite failed: ${e.message}"
                    )
                }
            } finally {
                if (suiteCancelled.get()) {
                    _uiState.update {
                        it.copy(
                            isSuiteRunning = false,
                            suiteStatusText = "Suite Cancelled"
                        )
                    }
                }
            }
        }, "Vision-Suite").apply {
            isDaemon = true
            start()
        }
    }

    fun stopSuite() {
        suiteCancelled.set(true)
        val t = suiteThread
        suiteThread = null
        t?.interrupt()
        if (_uiState.value.benchmarkSnapshot.isRunning) {
            stopBenchmark()
        }
        _uiState.update {
            it.copy(
                isSuiteRunning = false,
                suiteStatusText = null
            )
        }
    }

    private fun startPipeline() {
        synchronized(lifecycleLock) {
            if (isRecordingLocked || cameraEngine.isVideoRecordingActive) {
                _uiState.update {
                    it.copy(
                        isEnabled = false,
                        isRecordingLocked = true,
                        isSoftPaused = false,
                        softPauseReason = null,
                        errorMessage = RECORDING_LOCK_MSG
                    )
                }
                return
            }
            if (_uiState.value.isEnabled && (frameTap != null || videoReplaySource != null)) return

            val sourceMode = _uiState.value.inputSource
            val thread = HandlerThread("Vision-Infer", Process.THREAD_PRIORITY_BACKGROUND).apply { start() }
            val handler = Handler(thread.looper)

            if (sourceMode == VisionInputSource.REPLAY_MP4) {
                cameraEngine.setVisionAnalysisSurface(null)
                val replay = VisionVideoReplaySource(
                    videoFile = replayVideoFile,
                    minIntervalNsProvider = {
                        val ms = currentThermalMode.targetIntervalMs
                        if (ms == Long.MAX_VALUE) Long.MAX_VALUE else ms * 1_000_000L
                    },
                    isPausedProvider = { isPipelineSoftPaused() },
                    onFrameReady = { scratch ->
                        handler.post { processFrameOnInferThread(scratch) }
                    },
                    onPreviewBitmapReady = { bmp ->
                        _replayPreviewBitmap.value = bmp
                    }
                )
                try {
                    replay.start()
                } catch (e: Exception) {
                    thread.quitSafely()
                    _uiState.update {
                        it.copy(
                            isEnabled = false,
                            errorMessage = "Replay start failed: ${e.message}"
                        )
                    }
                    return
                }
                videoReplaySource = replay
                frameTap = null
            } else {
                _replayPreviewBitmap.value = null
                val tapSize = cameraEngine.querySupportedVisionTapSize(640, 360)
                val tap = VisionFrameTap(
                    width = tapSize.width,
                    height = tapSize.height,
                    rotationProvider = { cameraEngine.getCurrentEffectiveSensorRotation() },
                    minIntervalNsProvider = {
                        val ms = currentThermalMode.targetIntervalMs
                        if (ms == Long.MAX_VALUE) Long.MAX_VALUE else ms * 1_000_000L
                    },
                    isPausedProvider = { isPipelineSoftPaused() },
                    onFrameReady = { scratch ->
                        handler.post { processFrameOnInferThread(scratch) }
                    }
                )

                val surface = tap.start()
                val attached = cameraEngine.setVisionAnalysisSurface(surface)
                if (!attached) {
                    tap.stop()
                    thread.quitSafely()
                    _uiState.update {
                        it.copy(
                            isEnabled = false,
                            errorMessage = "Cannot start Vision while video recording is active"
                        )
                    }
                    return
                }
                frameTap = tap
                videoReplaySource = null
            }

            inferThread = thread
            inferHandler = handler
            fpsWindowStartNs = 0L
            fpsWindowFrames = 0
            currentFps = 0f
            lastHealthLogNs = 0L

            _uiState.update {
                it.copy(
                    isEnabled = true,
                    isLoadingModel = true,
                    errorMessage = null,
                    csvReportPath = csvOutputFile.absolutePath
                )
            }
            syncPauseUiState()
            reloadDetectorAsync()
        }
    }

    private fun reloadDetectorAsync() {
        val handler = inferHandler ?: return
        val model = _uiState.value.selectedModel
        val delegate = _uiState.value.selectedDelegate
        _uiState.update { it.copy(isLoadingModel = true, errorMessage = null) }

        handler.post {
            try {
                detector?.close()
                detector = null

                val nextDetector = TfliteVisionDetector(context, model, delegate)
                nextDetector.load()
                detector = nextDetector
                fpsWindowStartNs = 0L
                fpsWindowFrames = 0
                currentFps = 0f

                val tapDesc = if (videoReplaySource != null) "mp4:${replayVideoFile.name}" else "${frameTap?.width}x${frameTap?.height}"
                AppLogger.i(
                    "VisionTrace",
                    "MODEL_LOAD | model=${model.id} | reqDel=${delegate.id} | activeDel=${nextDetector.activeDelegateLabel} | cores=${Runtime.getRuntime().availableProcessors()} | tap=$tapDesc"
                )

                _uiState.update {
                    it.copy(
                        isLoadingModel = false,
                        activeDelegateLabel = nextDetector.activeDelegateLabel,
                        errorMessage = null
                    )
                }
            } catch (t: Throwable) {
                AppLogger.e(TAG, "Failed to load ${model.displayName} (${delegate.shortLabel})", t)
                detector = null
                _uiState.update {
                    it.copy(
                        isLoadingModel = false,
                        activeDelegateLabel = "Load Failed",
                        errorMessage = "Model load failed: ${t.message ?: t::class.java.simpleName}"
                    )
                }
            }
        }
    }

    private fun processFrameOnInferThread(scratch: YuvFrameScratchBuffer) {
        try {
            val activeDetector = detector ?: return
            if (!_uiState.value.isEnabled || isPipelineSoftPaused()) return

            val out = activeDetector.detect(scratch, confidenceThreshold)
            val nowNs = SystemClock.elapsedRealtimeNanos()

            if (fpsWindowStartNs == 0L) {
                fpsWindowStartNs = nowNs
                fpsWindowFrames = 1
            } else {
                fpsWindowFrames++
                val dtNs = nowNs - fpsWindowStartNs
                if (dtNs >= 1_000_000_000L) {
                    currentFps = fpsWindowFrames * 1_000_000_000f / dtNs.toFloat()
                    fpsWindowStartNs = nowNs
                    fpsWindowFrames = 0
                }
            }

            val tTrack0 = System.nanoTime()
            val imuDelta = imuPitchDeltaProvider()
            val ipmTransform = PrecomputedIpmTransform(
                params = calibrationProvider(),
                intrinsics = intrinsicsProvider(),
                imuPitchDeltaDeg = imuDelta
            )
            val trackedObjects = trackManager.update(out.detections, ipmTransform, scratch.timestampNs)
            val trackingMs = (System.nanoTime() - tTrack0) / 1_000_000f
            val confirmedCount = trackedObjects.count { it.status == VisionTrackStatus.CONFIRMED }

            val dropped = activeDroppedBusy()
            if (debugLogsEnabled) {
                val topDet = out.detections.maxByOrNull { it.confidence }
                val topStr = if (topDet != null) {
                    String.format(Locale.US, "%s:%.2f", topDet.label, topDet.confidence)
                } else {
                    "none"
                }
                AppLogger.d(
                    "VisionTrace",
                    String.format(
                        Locale.US,
                        "FRAME | model=%s | del=%s | src=%dx%d@%d | copy=%.2f | pre=%.2f | inf=%.2f | post=%.2f | trk=%.2f | tot=%.2f | gap=%.1f | fps=%.1f | dets=%d | trks=%d | top=%s | cb=%d | disp=%d | dBusy=%d | dCad=%d | dPaus=%d | thrm=%s | temp=%.1f",
                        activeDetector.modelSpec.id,
                        out.activeDelegateLabel,
                        scratch.width,
                        scratch.height,
                        scratch.rotationDeg,
                        activeCopyMs(),
                        out.preprocessMs,
                        out.inferMs,
                        out.postprocessMs,
                        trackingMs,
                        out.totalMs,
                        activeGapMs(),
                        currentFps,
                        out.detections.size,
                        confirmedCount,
                        topStr,
                        activeTotalCallbacks(),
                        activeDispatchedFrames(),
                        dropped,
                        activeDroppedCadence(),
                        activeDroppedPaused(),
                        currentThermalMode.name,
                        currentBatteryTempC
                    )
                )
            }
            val result = VisionFrameResult(
                frameTimestampNs = scratch.timestampNs,
                detections = out.detections,
                preprocessMs = out.preprocessMs,
                inferMs = out.inferMs,
                postprocessMs = out.postprocessMs,
                totalMs = out.totalMs,
                effectiveFps = currentFps,
                modelSpec = activeDetector.modelSpec,
                requestedDelegate = activeDetector.requestedDelegate,
                activeDelegateLabel = out.activeDelegateLabel,
                thermalMode = currentThermalMode,
                batteryTempC = currentBatteryTempC,
                droppedBusyFrames = dropped,
                tracks = trackedObjects,
                trackingMs = trackingMs,
                imuPitchDeltaDeg = imuDelta
            )
            _latestResult.value = result
            if (_uiState.value.confirmedTrackCount != confirmedCount) {
                _uiState.update { it.copy(confirmedTrackCount = confirmedCount) }
            }

            if (lastHealthLogNs == 0L || (nowNs - lastHealthLogNs) >= HEALTH_LOG_INTERVAL_NS) {
                lastHealthLogNs = nowNs
                AppLogger.i(
                    "VisionHealth",
                    String.format(
                        Locale.US,
                        "model=%s | del=%s | fps=%.1f | tot=%.1fms | dets=%d | trk=%d | trkMs=%.2f | dBusy=%d | thrm=%s | temp=%.1fC",
                        activeDetector.modelSpec.id,
                        out.activeDelegateLabel,
                        currentFps,
                        out.totalMs,
                        out.detections.size,
                        confirmedCount,
                        trackingMs,
                        dropped,
                        currentThermalMode.name,
                        currentBatteryTempC
                    )
                )
            }

            val shouldFinishBench = benchmarkRunner.recordFrame(
                preprocessMs = out.preprocessMs,
                inferMs = out.inferMs,
                postprocessMs = out.postprocessMs,
                totalMs = out.totalMs,
                detectionCount = out.detections.size,
                activeDelegateLabel = out.activeDelegateLabel,
                currentTempC = currentBatteryTempC,
                totalDroppedBusy = dropped,
                nowMonoNs = nowNs
            )
            if (shouldFinishBench) {
                val benchResult = benchmarkRunner.finish(nowNs)
                if (benchResult != null) {
                    finalizeBenchmarkResult(benchResult, reason = "completed")
                }
            } else if (_uiState.value.benchmarkSnapshot.isRunning) {
                if (lastBenchSnapshotEmitNs == 0L || (nowNs - lastBenchSnapshotEmitNs) >= 1_000_000_000L) {
                    lastBenchSnapshotEmitNs = nowNs
                    _uiState.update {
                        it.copy(benchmarkSnapshot = benchmarkRunner.snapshot(nowNs))
                    }
                }
            }
        } catch (t: Throwable) {
            AppLogger.e(TAG, "Inference frame error: ${t.message}", t)
            _uiState.update {
                it.copy(errorMessage = "Inference error: ${t.message ?: t::class.java.simpleName}")
            }
        } finally {
            markActiveInferenceComplete()
        }
    }

    private fun finalizeBenchmarkResult(result: VisionBenchmarkResult, reason: String) {
        try {
            VisionBenchmarkRunner.appendResultToCsv(csvOutputFile, result)
        } catch (e: Exception) {
            AppLogger.e(TAG, "Failed to write benchmark CSV", e)
        }

        AppLogger.i(
            "VisionBenchmark",
            String.format(
                Locale.US,
                "BENCH_%s | src=%s | model=%s | req=%s | active=%s | frames=%d | mean=%.2fms | p50=%.2fms | p95=%.2fms | max=%.2fms | fps=%.1f | dets=%.2f | dT=%.2fC | passLat=%s | passTherm=%s",
                reason.uppercase(Locale.US),
                _uiState.value.inputSource.id,
                result.modelSpec.id,
                result.requestedDelegate.id,
                result.activeDelegateLabel,
                result.measuredFrames,
                result.meanTotalMs,
                result.p50TotalMs,
                result.p95TotalMs,
                result.maxTotalMs,
                result.effectiveFps,
                result.avgDetections,
                result.deltaTempC,
                result.passLatency30ms,
                result.passThermal2C
            )
        )

        _uiState.update { state ->
            state.copy(
                benchmarkSnapshot = VisionBenchmarkSnapshot(),
                completedRuns = (listOf(result) + state.completedRuns).take(12),
                csvReportPath = csvOutputFile.absolutePath
            )
        }
    }

    private fun stopPipeline() {
        val pendingResult = synchronized(lifecycleLock) {
            val res = benchmarkRunner.finish(SystemClock.elapsedRealtimeNanos())
            cameraEngine.setVisionAnalysisSurface(null)
            frameTap?.stop()
            frameTap = null
            videoReplaySource?.stop()
            videoReplaySource = null

            val handler = inferHandler
            val thread = inferThread
            val det = detector
            detector = null
            inferHandler = null
            inferThread = null

            if (handler != null && thread != null) {
                handler.post {
                    try {
                        det?.close()
                    } catch (_: Exception) {}
                }
                thread.quitSafely()
                try {
                    thread.join(500)
                } catch (_: InterruptedException) {}
            } else {
                try {
                    det?.close()
                } catch (_: Exception) {}
            }

            _latestResult.value = null
            _replayPreviewBitmap.value = null
            trackManager.reset()
            _uiState.update {
                it.copy(
                    isEnabled = false,
                    isLoadingModel = false,
                    isSoftPaused = false,
                    softPauseReason = null,
                    confirmedTrackCount = 0,
                    activeDelegateLabel = "Idle",
                    benchmarkSnapshot = VisionBenchmarkSnapshot()
                )
            }
            res
        }
        if (pendingResult != null) {
            finalizeBenchmarkResult(pendingResult, reason = "stopped_on_disable")
        }
    }

    private fun isPipelineSoftPaused(): Boolean {
        val state = _uiState.value
        return VisionPauseEvaluator.evaluatePauseReason(
            isEnabled = state.isEnabled,
            isRecordingLocked = isRecordingLocked,
            thermalMode = currentThermalMode,
            inputSource = state.inputSource,
            isCameraViewportVisible = isCameraViewportVisible,
            isVisionTabVisible = isVisionTabVisible,
            isSuiteRunning = state.isSuiteRunning
        ) != null
    }

    private fun syncPauseUiState() {
        val state = _uiState.value
        val reason = VisionPauseEvaluator.evaluatePauseReason(
            isEnabled = state.isEnabled,
            isRecordingLocked = isRecordingLocked,
            thermalMode = currentThermalMode,
            inputSource = state.inputSource,
            isCameraViewportVisible = isCameraViewportVisible,
            isVisionTabVisible = isVisionTabVisible,
            isSuiteRunning = state.isSuiteRunning
        )
        val paused = reason != null && state.isEnabled
        if (state.isSoftPaused != paused || state.softPauseReason != reason) {
            if (state.isEnabled && !isRecordingLocked) {
                AppLogger.i(TAG, if (paused) "Vision soft-paused: $reason" else "Vision resumed")
            }
            _uiState.update {
                it.copy(
                    isSoftPaused = paused,
                    softPauseReason = reason
                )
            }
            if (paused) {
                _latestResult.value = null
                trackManager.reset()
                if (state.confirmedTrackCount != 0) {
                    _uiState.update { it.copy(confirmedTrackCount = 0) }
                }
            }
        }
    }

    private fun activeDroppedBusy(): Long = frameTap?.droppedBusyFrames ?: videoReplaySource?.droppedBusyFrames ?: 0L
    private fun activeCopyMs(): Float = frameTap?.lastCopyMs ?: videoReplaySource?.lastCopyMs ?: 0f
    private fun activeGapMs(): Float = frameTap?.lastFrameGapMs ?: videoReplaySource?.lastFrameGapMs ?: 0f
    private fun activeTotalCallbacks(): Long = frameTap?.totalCallbacks ?: videoReplaySource?.totalCallbacks ?: 0L
    private fun activeDispatchedFrames(): Long = frameTap?.dispatchedFrames ?: videoReplaySource?.dispatchedFrames ?: 0L
    private fun activeDroppedCadence(): Long = frameTap?.droppedCadenceFrames ?: videoReplaySource?.droppedCadenceFrames ?: 0L
    private fun activeDroppedPaused(): Long = frameTap?.droppedPausedFrames ?: videoReplaySource?.droppedPausedFrames ?: 0L
    private fun markActiveInferenceComplete() {
        frameTap?.markInferenceComplete()
        videoReplaySource?.markInferenceComplete()
    }

    fun release() {
        stopSuite()
        stopPipeline()
    }
}
