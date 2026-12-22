package com.bajajauto.roadsense.chart

import com.bajajauto.roadsense.ui.components.gl.BevGlyphAtlasMetrics
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Immutable snapshot of UI viewport & user-control configuration consumed by the off-main-thread
 * Foxglove-style chart geometry worker.
 */
data class ChartGlConfig(
    val widthPx: Int = 0,
    val heightPx: Int = 0,
    val density: Float = 2f,
    val scaledDensity: Float = 2f,
    val selectedSignals: List<ChartSignal> = emptyList(),
    val layoutMode: ChartLayoutMode = ChartLayoutMode.GROUPED_BY_UNIT,
    val yScaleMode: ChartYScaleMode = ChartYScaleMode.AUTO,
    val timeWindowSec: Float = 15f,
    val isPaused: Boolean = false,
    val pausedSnapshot: SignalChartSnapshot? = null,
    val panOffsetSec: Double = 0.0,
    val yZoomFactor: Float = 1f,
    val cursorFrac: Float? = null
)

/**
 * Per-lane GL scissor clipping slice (`glScissor` bottom-left pixel coordinates) covering the
 * contiguous vertex sub-range inside [ChartGlFrameBuffers.traceBuffer].
 */
class ChartLaneTraceSlice {
    var firstVertex: Int = 0
    var vertexCount: Int = 0
    var scissorX: Int = 0
    var scissorYBottomUp: Int = 0
    var scissorW: Int = 0
    var scissorH: Int = 0
}

/**
 * Growable direct native `FloatBuffer` pool with 1.5x slack so steady-state chart frames incur
 * zero heap/GC allocations on either the background geometry worker or `GLThread`.
 */
class ChartFloatPool(initialFloats: Int) {
    var byteBuffer: ByteBuffer = allocateDirectFloats(initialFloats)
        private set
    var floatBuffer: FloatBuffer = byteBuffer.asFloatBuffer()
        private set
    var capacityFloats: Int = initialFloats
        private set
    var floatCount: Int = 0
        private set
    var backingArray: FloatArray = FloatArray(initialFloats)
        private set

    fun clear() {
        floatCount = 0
    }

    fun ensureAdditional(extraFloats: Int) {
        val required = floatCount + extraFloats
        if (required <= capacityFloats) return
        val grown = maxOf(required, (capacityFloats * 3) / 2)
        backingArray = backingArray.copyOf(grown)
        byteBuffer = allocateDirectFloats(grown)
        floatBuffer = byteBuffer.asFloatBuffer()
        capacityFloats = grown
    }

    fun put6(a: Float, b: Float, c: Float, d: Float, e: Float, f: Float) {
        ensureAdditional(6)
        val arr = backingArray
        var i = floatCount
        arr[i++] = a; arr[i++] = b; arr[i++] = c
        arr[i++] = d; arr[i++] = e; arr[i++] = f
        floatCount = i
    }

    fun put7(a: Float, b: Float, c: Float, d: Float, e: Float, f: Float, g: Float) {
        ensureAdditional(7)
        val arr = backingArray
        var i = floatCount
        arr[i++] = a; arr[i++] = b; arr[i++] = c
        arr[i++] = d; arr[i++] = e; arr[i++] = f; arr[i++] = g
        floatCount = i
    }

    fun put8(a: Float, b: Float, c: Float, d: Float, e: Float, f: Float, g: Float, h: Float) {
        ensureAdditional(8)
        val arr = backingArray
        var i = floatCount
        arr[i++] = a; arr[i++] = b; arr[i++] = c; arr[i++] = d
        arr[i++] = e; arr[i++] = f; arr[i++] = g; arr[i++] = h
        floatCount = i
    }

    fun flipDirectBuffer(): FloatBuffer {
        val fb = floatBuffer
        fb.clear()
        if (floatCount > 0) {
            fb.put(backingArray, 0, floatCount)
        }
        fb.flip()
        return fb
    }

    companion object {
        private fun allocateDirectFloats(floatCapacity: Int): ByteBuffer =
            ByteBuffer.allocateDirect(floatCapacity * 4).order(ByteOrder.nativeOrder())
    }
}

/**
 * One triple-buffer slot holding all pre-computed GLES 3.0 vertex streams for a single chart frame.
 */
class ChartGlFrameBuffers {
    val solidPool = ChartFloatPool(initialFloats = 4096)   // 6 floats/vert (GL_TRIANGLES)
    val linePool = ChartFloatPool(initialFloats = 2048)    // 6 floats/vert (GL_LINES)
    val tracePool = ChartFloatPool(initialFloats = 32768)  // 7 floats/vert (GL_TRIANGLES AA segments)
    val textPool = ChartFloatPool(initialFloats = 16384)   // 8 floats/vert (GL_TRIANGLES glyph quads)

    val laneSlices = Array(ChartSignal.COUNT) { ChartLaneTraceSlice() }
    var laneSliceCount: Int = 0
    var viewportW: Int = 0
    var viewportH: Int = 0

    var solidVertexCount: Int = 0
    var lineVertexCount: Int = 0
    var traceVertexCount: Int = 0
    var textVertexCount: Int = 0

    fun finalizeBuffers(w: Int, h: Int) {
        viewportW = w
        viewportH = h
        solidVertexCount = solidPool.floatCount / ChartGlGeometryBuilder.SOLID_FLOATS
        lineVertexCount = linePool.floatCount / ChartGlGeometryBuilder.LINE_FLOATS
        traceVertexCount = tracePool.floatCount / ChartGlGeometryBuilder.TRACE_FLOATS
        textVertexCount = textPool.floatCount / ChartGlGeometryBuilder.TEXT_FLOATS
        solidPool.flipDirectBuffer()
        linePool.flipDirectBuffer()
        tracePool.flipDirectBuffer()
        textPool.flipDirectBuffer()
    }
}

/**
 * Wait-free triple-buffer handoff between the background geometry worker (`Dispatchers.Default`)
 * and `GLSurfaceView`'s `GLThread`. Pointer swaps take ~20 ns and never block packing or GL draw.
 */
class ChartGlTripleBuffer {
    private val swapLock = Any()
    private var workerSlot = ChartGlFrameBuffers()
    private var middleSlot = ChartGlFrameBuffers()
    private var renderSlot = ChartGlFrameBuffers()
    private var hasNewFrame = false

    fun acquireWorkerBuffer(): ChartGlFrameBuffers = workerSlot

    fun publishWorkerBuffer() {
        synchronized(swapLock) {
            val tmp = middleSlot
            middleSlot = workerSlot
            workerSlot = tmp
            hasNewFrame = true
        }
    }

    /**
     * Returns the current render slot (`true` if new frame was swapped in, `false` if reusing last).
     */
    fun acquireRenderBuffer(): Pair<ChartGlFrameBuffers, Boolean> {
        synchronized(swapLock) {
            var swapped = false
            if (hasNewFrame) {
                val tmp = middleSlot
                middleSlot = renderSlot
                renderSlot = tmp
                hasNewFrame = false
                swapped = true
            }
            return renderSlot to swapped
        }
    }
}

/**
 * Foxglove / oscilloscope Y-axis auto-range stabilizer with asymmetric hysteresis:
 * expands immediately when live data leaves the current bounds, and shrinks cleanly only
 * when data occupies < 55% of the active span for [SHRINK_HOLD_FRAMES] consecutive frames.
 */
class ChartAutoBoundsStabilizer {
    private data class LaneState(
        var key: String = "",
        var minVal: Float = 0f,
        var maxVal: Float = 1f,
        var shrinkCounter: Int = 0,
        var initialized: Boolean = false
    )

    private val states = Array(ChartSignal.COUNT) { LaneState() }

    fun reset() {
        for (s in states) {
            s.initialized = false
            s.shrinkCounter = 0
        }
    }

    fun stabilize(
        laneIndex: Int,
        laneKey: String,
        target: SignalChartMath.AxisBounds
    ): SignalChartMath.AxisBounds {
        if (laneIndex !in states.indices) return target
        val state = states[laneIndex]
        if (!state.initialized || state.key != laneKey) {
            state.key = laneKey
            state.minVal = target.minVal
            state.maxVal = target.maxVal
            state.shrinkCounter = 0
            state.initialized = true
            return target
        }

        var lo = state.minVal
        var hi = state.maxVal
        val curSpan = (hi - lo).coerceAtLeast(1e-4f)
        val targetSpan = (target.maxVal - target.minVal).coerceAtLeast(1e-4f)

        val needExpandLo = target.minVal < lo
        val needExpandHi = target.maxVal > hi
        if (needExpandLo || needExpandHi) {
            lo = min(lo, target.minVal)
            hi = max(hi, target.maxVal)
            state.minVal = lo
            state.maxVal = hi
            state.shrinkCounter = 0
            return SignalChartMath.AxisBounds(lo, hi)
        }

        if (targetSpan < curSpan * 0.55f) {
            state.shrinkCounter++
            if (state.shrinkCounter >= SHRINK_HOLD_FRAMES) {
                state.minVal = target.minVal
                state.maxVal = target.maxVal
                state.shrinkCounter = 0
                return target
            }
        } else {
            state.shrinkCounter = 0
        }

        return SignalChartMath.AxisBounds(lo, hi)
    }

    companion object {
        private const val SHRINK_HOLD_FRAMES = 18
    }
}

/**
 * Pure-Kotlin off-main-thread geometry & text vertex builder inspired by Foxglove's Plot panel:
 * - Reads [SignalChartRingBuffer] off the UI thread (`ChartReadScratch`).
 * - Computes window min/max bounds & stabilized nice ticks in a single sample traversal.
 * - Downsamples traces via min/max/first/last column buckets and packs AA extruded segments.
 * - Formats inline numeric legends at 4 Hz (or immediately on pause/cursor) with zero `Formatter` churn.
 */
class ChartGlGeometryBuilder(
    ringCapacity: Int = SignalChartRingBuffer.DEFAULT_CAPACITY,
    channelCount: Int = ChartSignal.COUNT
) {
    companion object {
        const val SOLID_FLOATS = 6  // x, y, r, g, b, a
        const val LINE_FLOATS = 6   // x, y, r, g, b, a
        const val TRACE_FLOATS = 7  // x, y, r, g, b, a, edge
        const val TEXT_FLOATS = 8   // x, y, u, v, r, g, b, a
        private const val LEGEND_REFRESH_MS = 250L
    }

    private val scratch = ChartReadScratch(ringCapacity, channelCount)
    private val decimationBuckets = Array(512) { SignalChartMath.ColumnBucket() }
    private val boundsStabilizer = ChartAutoBoundsStabilizer()
    private val textSb = StringBuilder(64)

    // Pre-allocated per-channel window extrema filled in single pass
    private val windowMin = FloatArray(channelCount) { Float.NaN }
    private val windowMax = FloatArray(channelCount) { Float.NaN }

    // Cached layout state to reset hysteresis cleanly when config changes (0 allocs on steady state)
    private var lastSignalsRef: List<ChartSignal>? = null
    private var lastActiveIndices: IntArray = IntArray(0)
    private var lastLayoutMode: ChartLayoutMode? = null
    private var lastYScaleMode: ChartYScaleMode? = null
    private var lastYZoomQ: Int = 100
    private var lastLegendUpdateMs: Long = 0L
    private var lastCursorIdx: Int = -2
    private var lastPausedFlag: Boolean = false
    private val cachedLegendValues = Array(channelCount) { "--" }
    private val cachedMinStr = Array(channelCount) { "--" }
    private val cachedMaxStr = Array(channelCount) { "--" }

    // Unpacked ARGB color helpers (avoid Color allocations)
    private val colBorderR = 0x1F / 255f; private val colBorderG = 0x2A / 255f; private val colBorderB = 0x38 / 255f
    private val colLegendBgR = 0x0C / 255f; private val colLegendBgG = 0x12 / 255f; private val colLegendBgB = 0x1B / 255f
    private val colGridR = 0x22 / 255f; private val colGridG = 0x30 / 255f; private val colGridB = 0x42 / 255f
    private val colZeroR = 0x3A / 255f; private val colZeroG = 0x4A / 255f; private val colZeroB = 0x5E / 255f
    private val colAxisR = 0x90 / 255f; private val colAxisG = 0xA4 / 255f; private val colAxisB = 0xAE / 255f
    private val colUnitR = 0x64 / 255f; private val colUnitG = 0xB5 / 255f; private val colUnitB = 0xF6 / 255f
    private val colWhiteR = 0xEC / 255f; private val colWhiteG = 0xEF / 255f; private val colWhiteB = 0xF1 / 255f
    private val colSubR = 0x78 / 255f; private val colSubG = 0x90 / 255f; private val colSubB = 0x9C / 255f
    private val colCursorR = 1.0f; private val colCursorG = 0xCA / 255f; private val colCursorB = 0x28 / 255f
    private val colPillTxtR = 0x0A / 255f; private val colPillTxtG = 0x0E / 255f; private val colPillTxtB = 0x14 / 255f

    /**
     * Builds one complete GL frame into [out] using [atlas] metrics and current [ringBuffer] data.
     */
    fun buildFrame(
        out: ChartGlFrameBuffers,
        ringBuffer: SignalChartRingBuffer,
        config: ChartGlConfig,
        atlas: BevGlyphAtlasMetrics,
        nowMs: Long = System.currentTimeMillis(),
        liveClockSec: Double = Double.NaN
    ) {
        out.solidPool.clear()
        out.linePool.clear()
        out.tracePool.clear()
        out.textPool.clear()
        out.laneSliceCount = 0

        val canvasW = config.widthPx.toFloat()
        val canvasH = config.heightPx.toFloat()
        if (canvasW <= 8f || canvasH <= 8f) {
            out.finalizeBuffers(config.widthPx, config.heightPx)
            return
        }

        val density = config.density.coerceAtLeast(1f)
        val scaledDensity = config.scaledDensity.coerceAtLeast(1f)
        val lanes = SignalChartMath.buildLanes(config.selectedSignals, config.layoutMode)

        if (lanes.isEmpty()) {
            pushAlignedText(
                out.textPool,
                "Select signals or tap a preset (ACC / FCW / Sync / DSP)",
                canvasW * 0.5f,
                canvasH * 0.5f,
                11.0f * scaledDensity,
                atlas,
                Align.CENTER,
                colSubR, colSubG, colSubB, 1f
            )
            out.finalizeBuffers(config.widthPx, config.heightPx)
            return
        }

        val yZoomQ = (config.yZoomFactor * 100f).roundToInt()
        val signalsChanged = lastSignalsRef != config.selectedSignals
        val configChanged = signalsChanged ||
            lastLayoutMode != config.layoutMode ||
            lastYScaleMode != config.yScaleMode ||
            lastYZoomQ != yZoomQ
        if (signalsChanged) {
            lastSignalsRef = config.selectedSignals
            lastActiveIndices = IntArray(config.selectedSignals.size) { config.selectedSignals[it].ordinal }
        }
        if (configChanged) {
            lastLayoutMode = config.layoutMode
            lastYScaleMode = config.yScaleMode
            lastYZoomQ = yZoomQ
            boundsStabilizer.reset()
            lastLegendUpdateMs = 0L
        }

        val activeChannelIndices = lastActiveIndices
        val sampleCount: Int
        val tsArray: DoubleArray
        val chArrays: Array<FloatArray>
        val pausedSnap = config.pausedSnapshot
        if (config.isPaused && pausedSnap != null) {
            sampleCount = pausedSnap.count
            tsArray = pausedSnap.timestampsSec
            chArrays = pausedSnap.channels
        } else {
            sampleCount = ringBuffer.copyIntoScratch(scratch, activeChannelIndices)
            tsArray = scratch.timestampsSec
            chArrays = scratch.channels
        }

        val leftGutterPx = 46f * density
        val rightPadPx = 8f * density
        val topPadPx = 4f * density
        val bottomAxisPx = 20f * density
        val laneGapPx = 5f * density
        val legendBarH = 17f * density

        val plotLeft = leftGutterPx
        val plotRight = (canvasW - rightPadPx).coerceAtLeast(plotLeft + 20f)
        val plotWidth = (plotRight - plotLeft).coerceAtLeast(1f)
        val plotAreaTop = topPadPx
        val plotAreaBottom = (canvasH - bottomAxisPx).coerceAtLeast(plotAreaTop + 24f)
        val plotAreaH = plotAreaBottom - plotAreaTop

        val latestSampleTimeSec = if (sampleCount > 0) tsArray[sampleCount - 1] else 0.0
        val oldestTimeSec = if (sampleCount > 0) tsArray[0] else latestSampleTimeSec
        // Advance live head smoothly at 60 Hz between 20 Hz samples (clamped to +120 ms if feed stalls)
        val latestTimeSec = if (!config.isPaused && sampleCount > 0 && liveClockSec.isFinite()) {
            liveClockSec.coerceIn(latestSampleTimeSec, latestSampleTimeSec + 0.12)
        } else {
            latestSampleTimeSec
        }
        val maxPanSec = max(0.0, (latestTimeSec - oldestTimeSec) - (config.timeWindowSec * 0.1))
        val effectivePanSec = config.panOffsetSec.coerceIn(0.0, maxPanSec)
        val tEnd = latestTimeSec - effectivePanSec
        val tStart = tEnd - config.timeWindowSec.toDouble()

        val packedRange = SignalChartMath.findVisibleIndexRange(tsArray, sampleCount, tStart, tEnd)
        val startIdx = SignalChartMath.unpackStart(packedRange)
        val endIdx = SignalChartMath.unpackEnd(packedRange)

        val cursorTimeSec = if (config.cursorFrac != null && sampleCount > 0) {
            tStart + config.cursorFrac.toDouble() * config.timeWindowSec.toDouble()
        } else null
        val cursorIdx = if (cursorTimeSec != null && sampleCount > 0) {
            findNearestIndex(tsArray, sampleCount, cursorTimeSec)
        } else -1

        // Single-pass visible min/max per active signal
        if (sampleCount > 0 && startIdx <= endIdx && startIdx >= 0) {
            for (sIdx in activeChannelIndices) {
                val ch = chArrays[sIdx]
                var sMin = Float.POSITIVE_INFINITY
                var sMax = Float.NEGATIVE_INFINITY
                val hi = min(endIdx, ch.size - 1)
                for (i in startIdx..hi) {
                    val v = ch[i]
                    if (v.isFinite()) {
                        if (v < sMin) sMin = v
                        if (v > sMax) sMax = v
                    }
                }
                windowMin[sIdx] = sMin
                windowMax[sIdx] = sMax
            }
        } else {
            for (sIdx in activeChannelIndices) {
                windowMin[sIdx] = Float.NaN
                windowMax[sIdx] = Float.NaN
            }
        }

        // Throttle inline legend numeric formatting to 4 Hz while live (instant when paused/cursor)
        val refreshLegendText = config.isPaused ||
            lastPausedFlag != config.isPaused ||
            cursorIdx != lastCursorIdx ||
            (nowMs - lastLegendUpdateMs) >= LEGEND_REFRESH_MS
        if (refreshLegendText) {
            lastLegendUpdateMs = nowMs
            lastCursorIdx = cursorIdx
            lastPausedFlag = config.isPaused
            val readoutIdx = if (cursorIdx in 0 until sampleCount) cursorIdx else sampleCount - 1
            for (sig in config.selectedSignals) {
                val ord = sig.ordinal
                val curVal = if (readoutIdx in 0 until sampleCount) chArrays[ord][readoutIdx] else Float.NaN
                cachedLegendValues[ord] = formatSignalNoAlloc(curVal, sig.decimals)
                val wMin = windowMin[ord]
                val wMax = windowMax[ord]
                cachedMinStr[ord] = if (wMin.isFinite()) formatSignalNoAlloc(wMin, sig.decimals) else "--"
                cachedMaxStr[ord] = if (wMax.isFinite()) formatSignalNoAlloc(wMax, sig.decimals) else "--"
            }
        }

        val laneCount = lanes.size
        val totalGaps = laneGapPx * (laneCount - 1)
        val rawLaneH = (plotAreaH - totalGaps) / laneCount
        val laneH = rawLaneH.coerceAtLeast(22f * density)

        val xTickCount = 5
        val numBuckets = (plotWidth * 0.28f).toInt().coerceIn(48, min(240, decimationBuckets.size))
        // Raise decimation threshold to 1,200 visible samples (~60s @ 20 Hz) to avoid bucket-boundary aliasing in <=60s windows
        val useDecimation = sampleCount > 0 && (endIdx - startIdx + 1) > maxOf(1200, numBuckets * 3 / 2)
        val halfTracePx = 0.9f * density
        val axisTextPx = 9.0f * scaledDensity
        val unitTextPx = 8.5f * scaledDensity
        val legendTextPx = 9.3f * scaledDensity
        val legendSubPx = 8.3f * scaledDensity
        val axisBaselineOffset = axisTextPx * 0.34f

        for (laneIdx in 0 until laneCount) {
            val lane = lanes[laneIdx]
            val laneTop = plotAreaTop + laneIdx * (laneH + laneGapPx)
            if (laneTop >= plotAreaBottom - 18f * density) break
            val laneBottom = min(laneTop + laneH, plotAreaBottom)
            val graphTop = (laneTop + legendBarH + 2f * density).coerceAtMost(laneBottom - 8f * density)
            val graphBottom = (laneBottom - 3f * density).coerceAtLeast(graphTop + 6f * density)
            val graphH = (graphBottom - graphTop).coerceAtLeast(1f)

            // Legend background header bar
            pushRect(
                out.solidPool,
                plotLeft + 1f, laneTop + 1f, plotRight - 1f, laneTop + legendBarH,
                colLegendBgR, colLegendBgG, colLegendBgB, 1f
            )

            // Lane outer border (4 edges)
            pushLineRect(out.linePool, plotLeft, laneTop, plotRight, laneBottom, colBorderR, colBorderG, colBorderB, 1f)

            // Vertical X grid lines
            for (xi in 1 until xTickCount) {
                val gx = plotLeft + (xi.toFloat() / xTickCount) * plotWidth
                pushLine2D(out.linePool, gx, graphTop, gx, graphBottom, colGridR, colGridG, colGridB, 0.35f)
            }

            val bounds = computeLaneBounds(lane, config.yScaleMode, config.yZoomFactor, laneIdx)
            val bMin = bounds.minVal
            val ySpan = (bounds.maxVal - bMin).coerceAtLeast(1e-4f)
            val targetTicks = when {
                graphH >= 110f * density -> 5
                graphH >= 64f * density -> 4
                else -> 3
            }
            val yTicks = if (lane.normalizedPercent) {
                floatArrayOf(0f, 50f, 100f)
            } else {
                SignalChartMath.computeNiceAxisTicks(bMin, bounds.maxVal, targetTicks)
            }

            // Lane unit header on left gutter
            val unitBaseline = laneTop + legendBarH - 4f * density
            pushAlignedText(
                out.textPool,
                lane.unit,
                plotLeft - 5f * density,
                unitBaseline,
                unitTextPx,
                atlas,
                Align.RIGHT,
                colUnitR, colUnitG, colUnitB, 1f
            )

            // Horizontal Y grid lines + left tick labels
            for (tVal in yTicks) {
                val normY = ((tVal - bMin) / ySpan).coerceIn(0f, 1f)
                val py = graphBottom - normY * graphH
                val isZero = abs(tVal) < 1e-4f && bMin < 0f && bounds.maxVal > 0f
                if (isZero) {
                    pushLine2D(out.linePool, plotLeft, py, plotRight, py, colZeroR, colZeroG, colZeroB, 1f)
                } else {
                    pushLine2D(out.linePool, plotLeft, py, plotRight, py, colGridR, colGridG, colGridB, 0.35f)
                }
                if (py >= graphTop - 2f * density && py <= graphBottom + 2f * density) {
                    val label = formatAxisTickNoAlloc(tVal, lane.normalizedPercent)
                    pushAlignedText(
                        out.textPool,
                        label,
                        plotLeft - 5f * density,
                        py + axisBaselineOffset,
                        axisTextPx,
                        atlas,
                        Align.RIGHT,
                        colAxisR, colAxisG, colAxisB, 1f
                    )
                }
            }

            // Trace vertex slice for this lane (with glScissor clip bounds)
            val slice = out.laneSlices[out.laneSliceCount]
            val startVert = out.tracePool.floatCount / TRACE_FLOATS
            val scX = floor(plotLeft).toInt().coerceIn(0, config.widthPx)
            val scRight = ceil(plotRight).toInt().coerceIn(scX, config.widthPx)
            val scTop = floor(graphTop - 1.5f).toInt().coerceIn(0, config.heightPx)
            val scBot = ceil(graphBottom + 1.5f).toInt().coerceIn(scTop, config.heightPx)
            slice.firstVertex = startVert
            slice.scissorX = scX
            slice.scissorYBottomUp = (config.heightPx - scBot).coerceAtLeast(0)
            slice.scissorW = (scRight - scX).coerceAtLeast(0)
            slice.scissorH = (scBot - scTop).coerceAtLeast(0)

            if (sampleCount > 0 && startIdx <= endIdx) {
                for (sig in lane.signals) {
                    val values = chArrays[sig.ordinal]
                    val sr = ((sig.colorArgb ushr 16) and 0xFF) / 255f
                    val sg = ((sig.colorArgb ushr 8) and 0xFF) / 255f
                    val sb = (sig.colorArgb and 0xFF) / 255f

                    val sigMin: Float
                    val sigSpan: Float
                    if (lane.normalizedPercent) {
                        val sbBounds = computeNormalizedSignalBounds(sig, config.yScaleMode)
                        sigMin = sbBounds.minVal
                        sigSpan = (sbBounds.maxVal - sbBounds.minVal).coerceAtLeast(1e-4f)
                    } else {
                        sigMin = bMin
                        sigSpan = ySpan
                    }

                    if (useDecimation && !sig.isStepSignal) {
                        packDecimatedTrace(
                            out.tracePool,
                            tsArray,
                            values,
                            startIdx,
                            endIdx,
                            tStart,
                            tEnd,
                            plotLeft,
                            plotWidth,
                            graphBottom,
                            graphH,
                            sigMin,
                            sigSpan,
                            numBuckets,
                            halfTracePx,
                            sr, sg, sb, 1f
                        )
                    } else {
                        packDirectTrace(
                            out.tracePool,
                            tsArray,
                            values,
                            startIdx,
                            endIdx,
                            tStart,
                            config.timeWindowSec.toDouble(),
                            plotLeft,
                            plotWidth,
                            graphBottom,
                            graphH,
                            sigMin,
                            sigSpan,
                            sig.isStepSignal,
                            halfTracePx,
                            sr, sg, sb, 1f
                        )
                    }

                    // Active cursor sample dot
                    if (cursorIdx in 0 until sampleCount) {
                        val cv = values[cursorIdx]
                        if (cv.isFinite()) {
                            val normX = ((tsArray[cursorIdx] - tStart) / config.timeWindowSec.toDouble()).toFloat()
                            if (normX in 0f..1f) {
                                val cx = plotLeft + normX * plotWidth
                                val cy = graphBottom - ((cv - sigMin) / sigSpan) * graphH
                                if (cy in (graphTop - 4f * density)..(graphBottom + 4f * density)) {
                                    pushHexDisc(out.solidPool, cx, cy, 3.6f * density, sr, sg, sb, 1f)
                                    pushHexDisc(out.solidPool, cx, cy, 1.5f * density, 1f, 1f, 1f, 1f)
                                }
                            }
                        }
                    }
                }
            }

            val endVert = out.tracePool.floatCount / TRACE_FLOATS
            slice.vertexCount = endVert - startVert
            out.laneSliceCount++

            // Inline Lane Legend (clipped cleanly by x position before plotRight)
            val legendBaseline = laneTop + legendBarH - 4f * density
            var cursorX = plotLeft + 6f * density
            for (sig in lane.signals) {
                val sr = ((sig.colorArgb ushr 16) and 0xFF) / 255f
                val sg = ((sig.colorArgb ushr 8) and 0xFF) / 255f
                val sb = (sig.colorArgb and 0xFF) / 255f
                val valStr = cachedLegendValues[sig.ordinal]
                val nameStr = if (lane.signals.size == 1) sig.displayName else sig.shortName
                textSb.setLength(0)
                textSb.append(nameStr).append(':').append(valStr)
                if (lane.normalizedPercent) textSb.append(sig.unit)
                val entryW = atlas.measureWidth(textSb, legendTextPx)
                if (cursorX + 9.5f * density + entryW > plotRight - 4f * density) break

                pushHexDisc(out.solidPool, cursorX + 3.5f * density, laneTop + legendBarH * 0.5f, 3.1f * density, sr, sg, sb, 1f)
                cursorX += 9.5f * density

                pushAlignedText(
                    out.textPool,
                    textSb,
                    cursorX,
                    legendBaseline,
                    legendTextPx,
                    atlas,
                    Align.LEFT,
                    colWhiteR, colWhiteG, colWhiteB, 1f
                )
                cursorX += entryW + 10f * density
            }

            // Right-aligned window min/max for single-signal lanes (zero duplicate scan!)
            if (lane.signals.size == 1 && sampleCount > 0 && startIdx <= endIdx && cursorX < plotRight - 96f * density) {
                val ord = lane.signals[0].ordinal
                val minS = cachedMinStr[ord]
                val maxS = cachedMaxStr[ord]
                if (minS != "--" && maxS != "--") {
                    textSb.setLength(0)
                    textSb.append("min:").append(minS).append(" max:").append(maxS)
                    pushAlignedText(
                        out.textPool,
                        textSb,
                        plotRight - 6f * density,
                        legendBaseline,
                        legendSubPx,
                        atlas,
                        Align.RIGHT,
                        colSubR, colSubG, colSubB, 1f
                    )
                }
            }
        }

        // Bottom X-axis relative time ticks
        val xAxisBaseline = canvasH - 5f * density
        for (xi in 0..xTickCount) {
            val frac = xi.toFloat() / xTickCount
            val gx = plotLeft + frac * plotWidth
            val relSec = (tStart + frac * config.timeWindowSec.toDouble()) - latestTimeSec
            textSb.setLength(0)
            if (abs(relSec) < 0.05) {
                if (effectivePanSec > 0.05) {
                    appendSignalValue(textSb, relSec.toFloat(), 1)
                    textSb.append('s')
                } else {
                    textSb.append("0.0s")
                }
            } else if (config.timeWindowSec >= 20f) {
                appendSignalValue(textSb, relSec.toFloat(), 0)
                textSb.append('s')
            } else {
                appendSignalValue(textSb, relSec.toFloat(), 1)
                textSb.append('s')
            }
            val align = when (xi) {
                0 -> Align.LEFT
                xTickCount -> Align.RIGHT
                else -> Align.CENTER
            }
            pushAlignedText(
                out.textPool,
                textSb,
                gx,
                xAxisBaseline,
                axisTextPx,
                atlas,
                align,
                colAxisR, colAxisG, colAxisB, 1f
            )
        }

        // Synchronized Crosshair Cursor across all lanes
        if (config.cursorFrac != null && sampleCount > 0) {
            val cx = if (cursorIdx in 0 until sampleCount) {
                val normX = ((tsArray[cursorIdx] - tStart) / config.timeWindowSec.toDouble()).toFloat().coerceIn(0f, 1f)
                plotLeft + normX * plotWidth
            } else {
                plotLeft + config.cursorFrac * plotWidth
            }
            pushLine2D(out.linePool, cx, plotAreaTop, cx, plotAreaBottom, colCursorR, colCursorG, colCursorB, 1f)

            val relSec = if (cursorIdx in 0 until sampleCount) {
                tsArray[cursorIdx] - latestTimeSec
            } else {
                (tStart + config.cursorFrac * config.timeWindowSec.toDouble()) - latestTimeSec
            }
            textSb.setLength(0)
            textSb.append("t=")
            appendSignalValue(textSb, relSec.toFloat(), 2)
            textSb.append('s')
            val pillW = atlas.measureWidth(textSb, axisTextPx) + 10f * density
            val pillH = 14f * density
            val pillLeft = (cx - pillW * 0.5f).coerceIn(plotLeft, plotRight - pillW)
            val pillTop = plotAreaBottom + 2f * density
            pushRect(out.solidPool, pillLeft, pillTop, pillLeft + pillW, pillTop + pillH, colCursorR, colCursorG, colCursorB, 0.94f)
            val pillBaseline = pillTop + pillH * 0.5f + axisBaselineOffset
            pushAlignedText(
                out.textPool,
                textSb,
                pillLeft + pillW * 0.5f,
                pillBaseline,
                axisTextPx,
                atlas,
                Align.CENTER,
                colPillTxtR, colPillTxtG, colPillTxtB, 1f
            )
        }

        out.finalizeBuffers(config.widthPx, config.heightPx)
    }

    private fun computeLaneBounds(
        lane: SignalChartMath.ChartLaneSpec,
        yScaleMode: ChartYScaleMode,
        yZoomFactor: Float,
        laneIndex: Int
    ): SignalChartMath.AxisBounds {
        if (lane.normalizedPercent) return SignalChartMath.AxisBounds(0f, 100f)
        val base = if (yScaleMode == ChartYScaleMode.FIXED) {
            SignalChartMath.computeFixedBounds(lane.signals)
        } else {
            var dMin = Float.POSITIVE_INFINITY
            var dMax = Float.NEGATIVE_INFINITY
            for (sig in lane.signals) {
                val lo = windowMin[sig.ordinal]
                val hi = windowMax[sig.ordinal]
                if (lo.isFinite() && hi.isFinite()) {
                    if (lo < dMin) dMin = lo
                    if (hi > dMax) dMax = hi
                }
            }
            val raw = if (!dMin.isFinite() || !dMax.isFinite()) {
                SignalChartMath.computeFixedBounds(lane.signals)
            } else if (lane.signals.all { it.isStepSignal }) {
                val lo = min(dMin, lane.signals.minOf { it.defaultMin })
                val hi = max(dMax, lane.signals.maxOf { it.defaultMax })
                val pad = max(0.25f, (hi - lo) * 0.12f)
                SignalChartMath.AxisBounds(lo - pad, hi + pad)
            } else {
                val span = dMax - dMin
                val defSpan = lane.signals.maxOf { it.defaultMax - it.defaultMin }.coerceAtLeast(1f)
                val minSpan = (defSpan * 0.04f).coerceAtLeast(0.5f)
                if (span < minSpan) {
                    val center = (dMin + dMax) * 0.5f
                    SignalChartMath.AxisBounds(center - minSpan * 0.5f, center + minSpan * 0.5f)
                } else {
                    val pad = span * 0.12f
                    SignalChartMath.AxisBounds(dMin - pad, dMax + pad)
                }
            }
            if (yScaleMode == ChartYScaleMode.AUTO) {
                boundsStabilizer.stabilize(laneIndex, lane.title, raw)
            } else {
                raw
            }
        }
        return if (yScaleMode == ChartYScaleMode.MANUAL && abs(yZoomFactor - 1f) > 0.005f) {
            val center = (base.minVal + base.maxVal) * 0.5f
            val halfSpan = ((base.maxVal - base.minVal) * 0.5f * yZoomFactor).coerceAtLeast(0.25f)
            SignalChartMath.AxisBounds(center - halfSpan, center + halfSpan)
        } else {
            base
        }
    }

    private fun computeNormalizedSignalBounds(
        sig: ChartSignal,
        yScaleMode: ChartYScaleMode
    ): SignalChartMath.AxisBounds {
        if (yScaleMode == ChartYScaleMode.FIXED) {
            return SignalChartMath.AxisBounds(sig.defaultMin, sig.defaultMax)
        }
        val dMin = windowMin[sig.ordinal]
        val dMax = windowMax[sig.ordinal]
        if (!dMin.isFinite() || !dMax.isFinite()) {
            return SignalChartMath.AxisBounds(sig.defaultMin, sig.defaultMax)
        }
        val span = dMax - dMin
        val minSpan = ((sig.defaultMax - sig.defaultMin) * 0.04f).coerceAtLeast(0.5f)
        return if (span < minSpan) {
            val c = (dMin + dMax) * 0.5f
            SignalChartMath.AxisBounds(c - minSpan * 0.5f, c + minSpan * 0.5f)
        } else {
            val pad = span * 0.12f
            SignalChartMath.AxisBounds(dMin - pad, dMax + pad)
        }
    }

    private fun packDecimatedTrace(
        pool: ChartFloatPool,
        tsArray: DoubleArray,
        values: FloatArray,
        startIdx: Int,
        endIdx: Int,
        tStart: Double,
        tEnd: Double,
        plotLeft: Float,
        plotWidth: Float,
        graphBottom: Float,
        graphH: Float,
        sigMin: Float,
        sigSpan: Float,
        numBuckets: Int,
        halfWidth: Float,
        r: Float, g: Float, b: Float, a: Float
    ) {
        val activeB = SignalChartMath.decimateMinMax(
            timestampsSec = tsArray,
            values = values,
            startIdx = startIdx,
            endIdx = endIdx,
            tStart = tStart,
            tEnd = tEnd,
            plotLeft = plotLeft,
            plotWidth = plotWidth,
            buckets = decimationBuckets,
            numBuckets = numBuckets
        )
        var started = false
        var prevX = 0f
        var prevY = 0f

        for (i in 0 until activeB) {
            val bucket = decimationBuckets[i]
            if (!bucket.hasData) {
                if (bucket.hasNaN) started = false
                continue
            }
            if (bucket.hasNaN) started = false

            val x = bucket.xPx
            val yFirst = graphBottom - ((bucket.firstVal - sigMin) / sigSpan) * graphH
            val yMin = graphBottom - ((bucket.minVal - sigMin) / sigSpan) * graphH
            val yMax = graphBottom - ((bucket.maxVal - sigMin) / sigSpan) * graphH
            val yLast = graphBottom - ((bucket.lastVal - sigMin) / sigSpan) * graphH

            if (!started) {
                prevX = x
                prevY = yFirst
                started = true
            } else {
                pushTraceSegment(pool, prevX, prevY, x, yFirst, halfWidth, r, g, b, a)
                prevX = x
                prevY = yFirst
            }

            if (abs(yMax - yMin) > 0.6f) {
                pushTraceSegment(pool, x, prevY, x, yMax, halfWidth, r, g, b, a)
                pushTraceSegment(pool, x, yMax, x, yMin, halfWidth, r, g, b, a)
                pushTraceSegment(pool, x, yMin, x, yLast, halfWidth, r, g, b, a)
                prevY = yLast
            } else if (abs(yLast - prevY) > 0.5f) {
                pushTraceSegment(pool, x, prevY, x, yLast, halfWidth, r, g, b, a)
                prevY = yLast
            }
        }
    }

    private fun packDirectTrace(
        pool: ChartFloatPool,
        tsArray: DoubleArray,
        values: FloatArray,
        startIdx: Int,
        endIdx: Int,
        tStart: Double,
        tSpan: Double,
        plotLeft: Float,
        plotWidth: Float,
        graphBottom: Float,
        graphH: Float,
        sigMin: Float,
        sigSpan: Float,
        isStep: Boolean,
        halfWidth: Float,
        r: Float, g: Float, b: Float, a: Float
    ) {
        if (tSpan <= 1e-6) return
        var started = false
        var prevX = 0f
        var prevY = 0f
        val hiIdx = min(endIdx, min(tsArray.size, values.size) - 1)

        for (i in startIdx..hiIdx) {
            val v = values[i]
            if (!v.isFinite()) {
                started = false
                continue
            }
            val normX = ((tsArray[i] - tStart) / tSpan).toFloat()
            val x = plotLeft + normX * plotWidth
            val y = graphBottom - ((v - sigMin) / sigSpan) * graphH
            if (!started) {
                prevX = x
                prevY = y
                started = true
            } else {
                if (isStep) {
                    pushTraceSegment(pool, prevX, prevY, x, prevY, halfWidth, r, g, b, a)
                    pushTraceSegment(pool, x, prevY, x, y, halfWidth, r, g, b, a)
                } else {
                    pushTraceSegment(pool, prevX, prevY, x, y, halfWidth, r, g, b, a)
                }
                prevX = x
                prevY = y
            }
        }
    }

    private fun pushTraceSegment(
        pool: ChartFloatPool,
        x0: Float, y0: Float,
        x1: Float, y1: Float,
        halfWidth: Float,
        r: Float, g: Float, b: Float, a: Float
    ) {
        val dx = x1 - x0
        val dy = y1 - y0
        val len = hypot(dx, dy)
        if (len < 0.05f) return
        val ux = dx / len
        val uy = dy / len
        // Subtle 0.4x end extension seals miter/bevel corners on sharp spikes with zero extra triangles
        val cap = halfWidth * 0.4f
        val ax0 = x0 - ux * cap
        val ay0 = y0 - uy * cap
        val ax1 = x1 + ux * cap
        val ay1 = y1 + uy * cap
        val nx = -uy * halfWidth
        val ny = ux * halfWidth

        val p0x = ax0 + nx; val p0y = ay0 + ny
        val p1x = ax0 - nx; val p1y = ay0 - ny
        val p2x = ax1 + nx; val p2y = ay1 + ny
        val p3x = ax1 - nx; val p3y = ay1 - ny

        pool.put7(p0x, p0y, r, g, b, a, 1f)
        pool.put7(p1x, p1y, r, g, b, a, -1f)
        pool.put7(p2x, p2y, r, g, b, a, 1f)

        pool.put7(p1x, p1y, r, g, b, a, -1f)
        pool.put7(p3x, p3y, r, g, b, a, -1f)
        pool.put7(p2x, p2y, r, g, b, a, 1f)
    }

    private fun pushRect(
        pool: ChartFloatPool,
        left: Float, top: Float, right: Float, bottom: Float,
        r: Float, g: Float, b: Float, a: Float
    ) {
        pool.put6(left, top, r, g, b, a)
        pool.put6(left, bottom, r, g, b, a)
        pool.put6(right, top, r, g, b, a)
        pool.put6(left, bottom, r, g, b, a)
        pool.put6(right, bottom, r, g, b, a)
        pool.put6(right, top, r, g, b, a)
    }

    private fun pushLine2D(
        pool: ChartFloatPool,
        x0: Float, y0: Float, x1: Float, y1: Float,
        r: Float, g: Float, b: Float, a: Float
    ) {
        pool.put6(x0, y0, r, g, b, a)
        pool.put6(x1, y1, r, g, b, a)
    }

    private fun pushLineRect(
        pool: ChartFloatPool,
        left: Float, top: Float, right: Float, bottom: Float,
        r: Float, g: Float, b: Float, a: Float
    ) {
        pushLine2D(pool, left, top, right, top, r, g, b, a)
        pushLine2D(pool, right, top, right, bottom, r, g, b, a)
        pushLine2D(pool, right, bottom, left, bottom, r, g, b, a)
        pushLine2D(pool, left, bottom, left, top, r, g, b, a)
    }

    private fun pushHexDisc(
        pool: ChartFloatPool,
        cx: Float, cy: Float, radius: Float,
        r: Float, g: Float, b: Float, a: Float
    ) {
        for (i in 0 until 6) {
            val a0 = HEX_COS[i] * radius; val b0 = HEX_SIN[i] * radius
            val a1 = HEX_COS[i + 1] * radius; val b1 = HEX_SIN[i + 1] * radius
            pool.put6(cx, cy, r, g, b, a)
            pool.put6(cx + a0, cy + b0, r, g, b, a)
            pool.put6(cx + a1, cy + b1, r, g, b, a)
        }
    }

    private enum class Align { LEFT, CENTER, RIGHT }

    private fun pushAlignedText(
        pool: ChartFloatPool,
        text: CharSequence,
        anchorX: Float,
        baselineY: Float,
        textSizePx: Float,
        atlas: BevGlyphAtlasMetrics,
        align: Align,
        r: Float, g: Float, b: Float, a: Float
    ) {
        val len = text.length
        if (len == 0) return
        val scale = atlas.scaleForTextSize(textSizePx)
        val totalW = if (align == Align.LEFT) 0f else atlas.measureWidth(text, textSizePx)
        val cellScreen = atlas.cellPx * scale
        val topY = baselineY - atlas.baselineInCellPx * scale
        val bottomY = topY + cellScreen
        val halfCell = cellScreen * 0.5f

        var cursorX = when (align) {
            Align.LEFT -> anchorX
            Align.CENTER -> anchorX - totalW * 0.5f
            Align.RIGHT -> anchorX - totalW
        }

        for (i in 0 until len) {
            val gIdx = BevGlyphAtlasMetrics.indexForChar(text[i])
            val adv = atlas.advancePx(gIdx, scale)
            val gx = cursorX + adv * 0.5f
            val lx = gx - halfCell
            val rx = gx + halfCell
            val u0 = atlas.u0(gIdx)
            val v0 = atlas.v0(gIdx)
            val u1 = atlas.u1(gIdx)
            val v1 = atlas.v1(gIdx)

            pool.put8(lx, topY, u0, v0, r, g, b, a)
            pool.put8(lx, bottomY, u0, v1, r, g, b, a)
            pool.put8(rx, topY, u1, v0, r, g, b, a)
            pool.put8(lx, bottomY, u0, v1, r, g, b, a)
            pool.put8(rx, bottomY, u1, v1, r, g, b, a)
            pool.put8(rx, topY, u1, v0, r, g, b, a)

            cursorX += adv
        }
    }

    private fun findNearestIndex(timestampsSec: DoubleArray, count: Int, targetTimeSec: Double): Int {
        if (count <= 0) return -1
        if (targetTimeSec <= timestampsSec[0]) return 0
        if (targetTimeSec >= timestampsSec[count - 1]) return count - 1
        var lo = 0
        var hi = count - 1
        while (lo <= hi) {
            val mid = (lo + hi) ushr 1
            val t = timestampsSec[mid]
            when {
                t < targetTimeSec -> lo = mid + 1
                t > targetTimeSec -> hi = mid - 1
                else -> return mid
            }
        }
        val prev = (lo - 1).coerceIn(0, count - 1)
        val next = lo.coerceIn(0, count - 1)
        return if ((targetTimeSec - timestampsSec[prev]) <= (timestampsSec[next] - targetTimeSec)) prev else next
    }

    private fun formatAxisTickNoAlloc(value: Float, isPercent: Boolean): String {
        textSb.setLength(0)
        if (isPercent) {
            textSb.append(value.toInt()).append('%')
            return textSb.toString()
        }
        val av = abs(value)
        when {
            abs(value - value.toInt()) < 0.01f && av < 10000f -> textSb.append(value.toInt())
            av >= 100f -> appendSignalValue(textSb, value, 0)
            av >= 10f -> appendSignalValue(textSb, value, 1)
            else -> appendSignalValue(textSb, value, 2)
        }
        return textSb.toString()
    }

    private fun formatSignalNoAlloc(value: Float, decimals: Int): String {
        if (!value.isFinite()) return "--"
        textSb.setLength(0)
        appendSignalValue(textSb, value, decimals)
        return textSb.toString()
    }

    private fun appendSignalValue(sb: StringBuilder, value: Float, decimals: Int) {
        if (!value.isFinite()) {
            sb.append("--")
            return
        }
        if (decimals == 0 || abs(value) >= 100_000f) {
            sb.append(value.roundToInt())
            return
        }
        val scale = if (decimals == 1) 10 else 100
        val scaled = (value * scale).roundToInt()
        val absScaled = abs(scaled)
        if (scaled < 0 && absScaled > 0) sb.append('-')
        sb.append(absScaled / scale)
        sb.append('.')
        val frac = absScaled % scale
        if (decimals == 2 && frac < 10) sb.append('0')
        sb.append(frac)
    }
}

private val HEX_COS = FloatArray(7) { i -> kotlin.math.cos(2.0 * Math.PI * i / 6.0).toFloat() }
private val HEX_SIN = FloatArray(7) { i -> kotlin.math.sin(2.0 * Math.PI * i / 6.0).toFloat() }
