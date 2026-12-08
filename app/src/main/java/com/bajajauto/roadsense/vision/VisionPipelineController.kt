package com.bajajauto.roadsense.vision

import android.content.Context
import android.os.Handler
import android.os.HandlerThread
import android.os.Process
import android.os.SystemClock
import com.bajajauto.roadsense.camera.CameraEngine
import com.bajajauto.roadsense.diagnostics.ThermalSeverity
import com.bajajauto.roadsense.logging.AppLogger
import com.bajajauto.roadsense.vision.benchmark.VisionBenchmarkRunner
import com.bajajauto.roadsense.vision.detector.TfliteVisionDetector
import com.bajajauto.roadsense.vision.detector.VisionDetector
import com.bajajauto.roadsense.vision.preprocess.YuvFrameScratchBuffer
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import java.io.File
import java.util.Locale

/**
 * Orchestrates the Phase 0 live-camera Vision inference and benchmark pipeline:
 * - Zero overhead when disabled (no ImageReader, no Interpreter, no Camera2 extra surface).
 * - Runs inference on a dedicated [HandlerThread] at `THREAD_PRIORITY_BACKGROUND`.
 * - Enforces [VisionThermalGuard] cadence throttling and auto-pause.
 */
class VisionPipelineController(
    private val context: Context,
    private val cameraEngine: CameraEngine
) {
    companion object {
        private const val TAG = "VisionPipeline"
    }

    private val _uiState = MutableStateFlow(VisionUiState())
    val uiState: StateFlow<VisionUiState> = _uiState.asStateFlow()

    private val _latestResult = MutableStateFlow<VisionFrameResult?>(null)
    val latestResult: StateFlow<VisionFrameResult?> = _latestResult.asStateFlow()

    private val lifecycleLock = Any()
    private val benchmarkRunner = VisionBenchmarkRunner()

    private var inferThread: HandlerThread? = null
    private var inferHandler: Handler? = null
    private var frameTap: VisionFrameTap? = null
    private var detector: VisionDetector? = null

    @Volatile
    private var currentThermalSeverity = ThermalSeverity.NOMINAL
    @Volatile
    private var currentBatteryTempC = 0f
    @Volatile
    private var currentThermalMode = VisionThermalMode.NOMINAL_10HZ
    @Volatile
    private var bypassThermalGuard = true
    @Volatile
    private var debugLogsEnabled = true
    @Volatile
    private var confidenceThreshold = 0.30f

    private var fpsWindowStartNs = 0L
    private var fpsWindowFrames = 0
    private var currentFps = 0f
    private var lastBenchSnapshotEmitNs = 0L

    private val csvOutputFile: File by lazy {
        val baseDir = context.getExternalFilesDir(null) ?: context.filesDir
        File(File(baseDir, "app_logs"), "vision_benchmark_results.csv")
    }

    fun setEnabled(enabled: Boolean) {
        if (enabled) {
            startPipeline()
        } else {
            stopPipeline()
        }
    }

    fun selectModel(model: VisionModelSpec) {
        val prev = _uiState.value.selectedModel
        if (prev == model) return
        if (_uiState.value.benchmarkSnapshot.isRunning) {
            stopBenchmark()
        }
        _uiState.update { it.copy(selectedModel = model, errorMessage = null) }
        if (_uiState.value.isEnabled) {
            reloadDetectorAsync()
        }
    }

    fun selectDelegate(delegate: VisionDelegateMode) {
        val prev = _uiState.value.selectedDelegate
        if (prev == delegate) return
        if (_uiState.value.benchmarkSnapshot.isRunning) {
            stopBenchmark()
        }
        _uiState.update { it.copy(selectedDelegate = delegate, errorMessage = null) }
        if (_uiState.value.isEnabled) {
            reloadDetectorAsync()
        }
    }

    fun setConfidenceThreshold(threshold: Float) {
        val clamped = threshold.coerceIn(0.15f, 0.85f)
        confidenceThreshold = clamped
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
    }

    fun startBenchmark(durationSec: Int) {
        if (!_uiState.value.isEnabled) {
            startPipeline()
        }
        val state = _uiState.value
        val nowNs = SystemClock.elapsedRealtimeNanos()
        val dropped = frameTap?.droppedBusyFrames ?: 0L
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
            TAG,
            "Started Vision benchmark: model=${state.selectedModel.id}, delegate=${state.selectedDelegate.id}, duration=${durationSec}s, startTemp=${currentBatteryTempC}C"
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

    private fun startPipeline() {
        synchronized(lifecycleLock) {
            if (_uiState.value.isEnabled && frameTap != null) return

            val tapSize = cameraEngine.querySupportedVisionTapSize(640, 360)
            val thread = HandlerThread("Vision-Infer", Process.THREAD_PRIORITY_DEFAULT).apply { start() }
            val handler = Handler(thread.looper)

            val tap = VisionFrameTap(
                width = tapSize.width,
                height = tapSize.height,
                rotationProvider = { cameraEngine.getCurrentEffectiveSensorRotation() },
                minIntervalNsProvider = {
                    val ms = currentThermalMode.targetIntervalMs
                    if (ms == Long.MAX_VALUE) Long.MAX_VALUE else ms * 1_000_000L
                },
                isPausedProvider = { currentThermalMode == VisionThermalMode.PAUSED_HOT },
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

            inferThread = thread
            inferHandler = handler
            frameTap = tap
            fpsWindowStartNs = 0L
            fpsWindowFrames = 0
            currentFps = 0f

            _uiState.update {
                it.copy(
                    isEnabled = true,
                    isLoadingModel = true,
                    errorMessage = null,
                    csvReportPath = csvOutputFile.absolutePath
                )
            }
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

                if (debugLogsEnabled) {
                    AppLogger.i(
                        "VisionTrace",
                        "MODEL_LOAD | model=${model.id} | reqDel=${delegate.id} | activeDel=${nextDetector.activeDelegateLabel} | cores=${Runtime.getRuntime().availableProcessors()} | tap=${frameTap?.width}x${frameTap?.height}"
                    )
                }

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
        val tap = frameTap
        try {
            val activeDetector = detector ?: return
            if (!_uiState.value.isEnabled || currentThermalMode == VisionThermalMode.PAUSED_HOT) return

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

            val dropped = tap?.droppedBusyFrames ?: 0L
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
                        "FRAME | model=%s | del=%s | src=%dx%d@%d | copy=%.2f | pre=%.2f | inf=%.2f | post=%.2f | tot=%.2f | gap=%.1f | fps=%.1f | dets=%d | top=%s | cb=%d | disp=%d | dBusy=%d | dCad=%d | dPaus=%d | thrm=%s | temp=%.1f",
                        activeDetector.modelSpec.id,
                        out.activeDelegateLabel,
                        scratch.width,
                        scratch.height,
                        scratch.rotationDeg,
                        tap?.lastCopyMs ?: 0f,
                        out.preprocessMs,
                        out.inferMs,
                        out.postprocessMs,
                        out.totalMs,
                        tap?.lastFrameGapMs ?: 0f,
                        currentFps,
                        out.detections.size,
                        topStr,
                        tap?.totalCallbacks ?: 0L,
                        tap?.dispatchedFrames ?: 0L,
                        dropped,
                        tap?.droppedCadenceFrames ?: 0L,
                        tap?.droppedPausedFrames ?: 0L,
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
                droppedBusyFrames = dropped
            )
            _latestResult.value = result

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
            tap?.markInferenceComplete()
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
                "BENCH_%s | model=%s | req=%s | active=%s | frames=%d | mean=%.2fms | p50=%.2fms | p95=%.2fms | max=%.2fms | fps=%.1f | dT=%.2fC | passLat=%s | passTherm=%s",
                reason.uppercase(Locale.US),
                result.modelSpec.id,
                result.requestedDelegate.id,
                result.activeDelegateLabel,
                result.measuredFrames,
                result.meanTotalMs,
                result.p50TotalMs,
                result.p95TotalMs,
                result.maxTotalMs,
                result.effectiveFps,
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
            _uiState.update {
                it.copy(
                    isEnabled = false,
                    isLoadingModel = false,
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

    fun release() {
        stopPipeline()
    }
}
