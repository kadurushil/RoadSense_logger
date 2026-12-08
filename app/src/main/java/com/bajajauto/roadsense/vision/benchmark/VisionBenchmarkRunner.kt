package com.bajajauto.roadsense.vision.benchmark

import com.bajajauto.roadsense.vision.VisionBenchmarkResult
import com.bajajauto.roadsense.vision.VisionBenchmarkSnapshot
import com.bajajauto.roadsense.vision.VisionDelegateMode
import com.bajajauto.roadsense.vision.VisionModelSpec
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.ceil

/**
 * Accumulates timed Phase 0 live-camera benchmark statistics:
 * - Discards [warmupFrames] initial frames so JIT / GPU shader / cache warmup does not skew latency.
 * - Computes exact mean, P50, P95, and max latency across preprocess, inference, postprocess, and total.
 * - Evaluates Phase 0 acceptance gates: mean & P95 total <= 30.0 ms, thermal rise < +2.0°C.
 */
class VisionBenchmarkRunner(
    private val warmupFrames: Int = DEFAULT_WARMUP_FRAMES
) {
    companion object {
        const val DEFAULT_WARMUP_FRAMES = 20
        const val LATENCY_GATE_MS = 30.0f
        const val THERMAL_RISE_GATE_C = 2.0f

        fun percentile(sorted: FloatArray, pct: Float): Float {
            if (sorted.isEmpty()) return 0f
            val idx = (ceil((pct / 100.0) * sorted.size).toInt() - 1).coerceIn(0, sorted.lastIndex)
            return sorted[idx]
        }

        fun csvHeader(): String =
            "timestamp_iso,model_id,model_name,requested_delegate,active_delegate,duration_sec,measured_frames," +
                "dropped_busy_frames,mean_pre_ms,mean_infer_ms,mean_post_ms,mean_total_ms,p50_total_ms," +
                "p95_total_ms,max_total_ms,effective_fps,avg_detections,start_temp_c,end_temp_c,peak_temp_c," +
                "delta_temp_c,thermal_throttle_events,thermal_pause_events,pass_latency_30ms,pass_thermal_2c,passed_all"

        fun toCsvRow(r: VisionBenchmarkResult): String {
            return listOf(
                r.timestampIso,
                r.modelSpec.id,
                r.modelSpec.displayName,
                r.requestedDelegate.id,
                r.activeDelegateLabel.replace(',', ';'),
                r.durationSec.toString(),
                r.measuredFrames.toString(),
                r.droppedBusyFrames.toString(),
                String.format(Locale.US, "%.2f", r.meanPreprocessMs),
                String.format(Locale.US, "%.2f", r.meanInferMs),
                String.format(Locale.US, "%.2f", r.meanPostprocessMs),
                String.format(Locale.US, "%.2f", r.meanTotalMs),
                String.format(Locale.US, "%.2f", r.p50TotalMs),
                String.format(Locale.US, "%.2f", r.p95TotalMs),
                String.format(Locale.US, "%.2f", r.maxTotalMs),
                String.format(Locale.US, "%.2f", r.effectiveFps),
                String.format(Locale.US, "%.2f", r.avgDetections),
                String.format(Locale.US, "%.1f", r.startTempC),
                String.format(Locale.US, "%.1f", r.endTempC),
                String.format(Locale.US, "%.1f", r.peakTempC),
                String.format(Locale.US, "%.2f", r.deltaTempC),
                r.thermalThrottleEvents.toString(),
                r.thermalPauseEvents.toString(),
                r.passLatency30ms.toString(),
                r.passThermal2C.toString(),
                r.passedAll.toString()
            ).joinToString(",")
        }

        fun appendResultToCsv(csvFile: File, result: VisionBenchmarkResult) {
            csvFile.parentFile?.mkdirs()
            val needsHeader = !csvFile.exists() || csvFile.length() == 0L
            csvFile.appendText(
                buildString {
                    if (needsHeader) appendLine(csvHeader())
                    appendLine(toCsvRow(result))
                }
            )
        }
    }

    private var isRunning = false
    private var modelSpec = VisionModelSpec.EFFICIENTDET_LITE0
    private var delegateMode = VisionDelegateMode.XNNPACK_CPU_4T
    private var activeDelegateLabel = ""
    private var targetDurationSec = 60
    private var startMonoNs = 0L
    private var startDroppedBusy = 0L
    private var latestDroppedBusy = 0L

    private var warmupSeen = 0
    private val preSamples = ArrayList<Float>(4096)
    private val inferSamples = ArrayList<Float>(4096)
    private val postSamples = ArrayList<Float>(4096)
    private val totalSamples = ArrayList<Float>(4096)
    private var detectionSum = 0L

    private var startTempC = 0f
    private var currentTempC = 0f
    private var peakTempC = 0f
    private var throttleEvents = 0
    private var pauseEvents = 0

    fun start(
        modelSpec: VisionModelSpec,
        delegateMode: VisionDelegateMode,
        durationSec: Int,
        startTempC: Float,
        startDroppedBusy: Long,
        nowMonoNs: Long
    ) {
        this.isRunning = true
        this.modelSpec = modelSpec
        this.delegateMode = delegateMode
        this.activeDelegateLabel = delegateMode.shortLabel
        this.targetDurationSec = durationSec.coerceAtLeast(1)
        this.startMonoNs = nowMonoNs
        this.startDroppedBusy = startDroppedBusy
        this.latestDroppedBusy = startDroppedBusy
        this.warmupSeen = 0
        this.preSamples.clear()
        this.inferSamples.clear()
        this.postSamples.clear()
        this.totalSamples.clear()
        this.detectionSum = 0L
        this.startTempC = startTempC
        this.currentTempC = startTempC
        this.peakTempC = startTempC
        this.throttleEvents = 0
        this.pauseEvents = 0
    }

    fun recordThermalState(tempC: Float, throttled: Boolean, paused: Boolean) {
        if (!isRunning) return
        if (tempC > 0f) {
            if (startTempC <= 0f) startTempC = tempC
            currentTempC = tempC
            if (tempC > peakTempC) peakTempC = tempC
        }
        if (throttled) throttleEvents++
        if (paused) pauseEvents++
    }

    /**
     * Records one frame and returns `true` when [targetDurationSec] has elapsed.
     */
    fun recordFrame(
        preprocessMs: Float,
        inferMs: Float,
        postprocessMs: Float,
        totalMs: Float,
        detectionCount: Int,
        activeDelegateLabel: String,
        currentTempC: Float,
        totalDroppedBusy: Long,
        nowMonoNs: Long
    ): Boolean {
        if (!isRunning) return false
        this.activeDelegateLabel = activeDelegateLabel
        this.latestDroppedBusy = totalDroppedBusy
        if (currentTempC > 0f) {
            if (startTempC <= 0f) startTempC = currentTempC
            this.currentTempC = currentTempC
            if (currentTempC > peakTempC) peakTempC = currentTempC
        }

        if (warmupSeen < warmupFrames) {
            warmupSeen++
        } else {
            preSamples.add(preprocessMs)
            inferSamples.add(inferMs)
            postSamples.add(postprocessMs)
            totalSamples.add(totalMs)
            detectionSum += detectionCount
        }

        val elapsedSec = ((nowMonoNs - startMonoNs) / 1_000_000_000L).toInt()
        return elapsedSec >= targetDurationSec
    }

    fun snapshot(nowMonoNs: Long): VisionBenchmarkSnapshot {
        if (!isRunning) return VisionBenchmarkSnapshot()
        val elapsedMs = ((nowMonoNs - startMonoNs) / 1_000_000L).coerceAtLeast(0L)
        val elapsedSec = (elapsedMs / 1000L).toInt()
        val n = totalSamples.size
        val meanTotal = if (n > 0) totalSamples.sum() / n else 0f
        val p95 = if (n > 0) percentile(totalSamples.toFloatArray().apply { sort() }, 95f) else 0f
        val fps = if (elapsedMs > 500L && n > 0) (n * 1000f / elapsedMs.toFloat()) else 0f
        val deltaTemp = if (startTempC > 0f && peakTempC > 0f) (peakTempC - startTempC) else 0f

        return VisionBenchmarkSnapshot(
            isRunning = true,
            modelSpec = modelSpec,
            delegateMode = delegateMode,
            activeDelegateLabel = activeDelegateLabel,
            durationSec = targetDurationSec,
            elapsedSec = elapsedSec,
            warmupFramesRemaining = (warmupFrames - warmupSeen).coerceAtLeast(0),
            measuredFrames = n,
            meanTotalMs = meanTotal,
            p95TotalMs = p95,
            effectiveFps = fps,
            startTempC = startTempC,
            currentTempC = currentTempC,
            peakTempC = peakTempC,
            deltaTempC = deltaTemp
        )
    }

    fun finish(nowMonoNs: Long, timestampIso: String = nowIso()): VisionBenchmarkResult? {
        if (!isRunning) return null
        isRunning = false

        val elapsedNs = (nowMonoNs - startMonoNs).coerceAtLeast(1L)
        val actualElapsedSec = (elapsedNs / 1_000_000_000L).toInt().coerceAtLeast(1)
        val n = totalSamples.size

        val meanPre = if (n > 0) preSamples.sum() / n else 0f
        val meanInf = if (n > 0) inferSamples.sum() / n else 0f
        val meanPost = if (n > 0) postSamples.sum() / n else 0f
        val meanTot = if (n > 0) totalSamples.sum() / n else 0f

        val sortedTotals = totalSamples.toFloatArray().apply { sort() }
        val p50 = percentile(sortedTotals, 50f)
        val p95 = percentile(sortedTotals, 95f)
        val maxTot = if (sortedTotals.isNotEmpty()) sortedTotals.last() else 0f

        val fps = if (n > 0) (n.toFloat() / (elapsedNs / 1_000_000_000f)) else 0f
        val avgDets = if (n > 0) (detectionSum.toFloat() / n) else 0f
        val deltaTemp = if (startTempC > 0f && peakTempC > 0f) (peakTempC - startTempC) else 0f
        val droppedDelta = (latestDroppedBusy - startDroppedBusy).coerceAtLeast(0L)

        val passLat = n > 0 && meanTot <= LATENCY_GATE_MS && p95 <= LATENCY_GATE_MS
        val passTherm = deltaTemp < THERMAL_RISE_GATE_C

        return VisionBenchmarkResult(
            timestampIso = timestampIso,
            modelSpec = modelSpec,
            requestedDelegate = delegateMode,
            activeDelegateLabel = activeDelegateLabel,
            durationSec = actualElapsedSec,
            measuredFrames = n,
            droppedBusyFrames = droppedDelta,
            meanPreprocessMs = meanPre,
            meanInferMs = meanInf,
            meanPostprocessMs = meanPost,
            meanTotalMs = meanTot,
            p50TotalMs = p50,
            p95TotalMs = p95,
            maxTotalMs = maxTot,
            effectiveFps = fps,
            avgDetections = avgDets,
            startTempC = startTempC,
            endTempC = currentTempC,
            peakTempC = peakTempC,
            deltaTempC = deltaTemp,
            thermalThrottleEvents = throttleEvents,
            thermalPauseEvents = pauseEvents,
            passLatency30ms = passLat,
            passThermal2C = passTherm
        )
    }

    private fun nowIso(): String {
        return SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss", Locale.US).format(Date())
    }
}
