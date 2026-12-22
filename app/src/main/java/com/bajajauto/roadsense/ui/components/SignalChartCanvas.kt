package com.bajajauto.roadsense.ui.components

import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Typeface
import kotlin.math.roundToInt
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.State
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.clearAndSetSemantics
import com.bajajauto.roadsense.chart.ChartLayoutMode
import com.bajajauto.roadsense.chart.ChartReadScratch
import com.bajajauto.roadsense.chart.ChartSignal
import com.bajajauto.roadsense.chart.ChartYScaleMode
import com.bajajauto.roadsense.chart.SignalChartMath
import com.bajajauto.roadsense.chart.SignalChartRingBuffer
import com.bajajauto.roadsense.chart.SignalChartSnapshot
import java.util.Locale
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min

/**
 * Hardware-isolated, zero-allocation vSignalyzer-style multi-signal oscilloscope canvas.
 *
 * - Reads [sampleTickState] strictly inside `DrawScope` so 20 Hz updates cause 0 Compose recompositions.
 * - Pre-allocates `Path`, `Paint`, scratch arrays, and min-max decimation buckets once per Composable.
 * - Supports `GROUPED_BY_UNIT`, `STACKED`, and `OVERLAY` (physical or normalized %) layouts,
 *   pinch X/Y zoom, 1-finger drag pan/scrub, tap crosshair cursor, and double-tap reset.
 */
@Composable
fun SignalChartCanvas(
    ringBuffer: SignalChartRingBuffer,
    sampleTickState: State<Long>,
    selectedSignals: List<ChartSignal>,
    layoutMode: ChartLayoutMode,
    yScaleMode: ChartYScaleMode,
    timeWindowSec: Float,
    isPaused: Boolean,
    pausedSnapshot: SignalChartSnapshot?,
    panOffsetSec: Double,
    yZoomFactor: Float,
    cursorFrac: Float?,
    onTimeWindowChanged: (Float) -> Unit,
    onYZoomChanged: (Float) -> Unit,
    onPanDeltaSec: (Double) -> Unit,
    onCursorTapped: (Float?) -> Unit,
    onDoubleTapReset: () -> Unit,
    modifier: Modifier = Modifier
) {
    val density = LocalDensity.current.density
    val scaledDensity = LocalDensity.current.fontScale * density

    val lanes = remember(selectedSignals, layoutMode) {
        SignalChartMath.buildLanes(selectedSignals, layoutMode)
    }
    val activeChannelIndices = remember(selectedSignals) {
        IntArray(selectedSignals.size) { selectedSignals[it].ordinal }
    }

    // Pre-allocated zero-GC scratch buffers & Skia Paint objects
    val liveScratch = remember(ringBuffer) { ChartReadScratch(ringBuffer.capacity, ringBuffer.channelCount) }
    val decimationBuckets = remember { Array(1024) { SignalChartMath.ColumnBucket() } }
    val tracePath = remember { Path() }
    val rectF = remember { RectF() }

    val legendBarPaint = remember {
        Paint().apply {
            style = Paint.Style.FILL
            color = 0xFF0C121B.toInt()
        }
    }
    val borderPaint = remember(density) {
        Paint().apply {
            style = Paint.Style.STROKE
            strokeWidth = 1f * density
            color = 0xFF1F2A38.toInt()
        }
    }
    val gridPaint = remember(density) {
        Paint().apply {
            style = Paint.Style.STROKE
            strokeWidth = 0.7f * density
            color = 0x55223042
        }
    }
    val zeroLinePaint = remember(density) {
        Paint().apply {
            style = Paint.Style.STROKE
            strokeWidth = 1.0f * density
            color = 0xFF3A4A5E.toInt()
        }
    }
    val tracePaint = remember(density) {
        Paint().apply {
            style = Paint.Style.STROKE
            strokeWidth = 1.6f * density
            strokeCap = Paint.Cap.BUTT
            strokeJoin = Paint.Join.BEVEL
        }
    }
    val dotPaint = remember {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.FILL
        }
    }
    val axisTextPaint = remember(scaledDensity) {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = 0xFF90A4AE.toInt()
            textSize = 9.0f * scaledDensity
            typeface = Typeface.MONOSPACE
            textAlign = Paint.Align.RIGHT
        }
    }
    val unitTextPaint = remember(scaledDensity) {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = 0xFF64B5F6.toInt()
            textSize = 8.5f * scaledDensity
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
            textAlign = Paint.Align.RIGHT
        }
    }
    val xAxisTextPaint = remember(scaledDensity) {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = 0xFF90A4AE.toInt()
            textSize = 9.0f * scaledDensity
            typeface = Typeface.MONOSPACE
            textAlign = Paint.Align.CENTER
        }
    }
    val legendTextPaint = remember(scaledDensity) {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = 0xFFECEFF1.toInt()
            textSize = 9.5f * scaledDensity
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
            textAlign = Paint.Align.LEFT
        }
    }
    val legendSubTextPaint = remember(scaledDensity) {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = 0xFF78909C.toInt()
            textSize = 8.5f * scaledDensity
            typeface = Typeface.MONOSPACE
            textAlign = Paint.Align.RIGHT
        }
    }
    val cursorLinePaint = remember(density) {
        Paint().apply {
            style = Paint.Style.STROKE
            strokeWidth = 1.2f * density
            color = 0xFFFFCA28.toInt()
        }
    }
    val cursorPillBgPaint = remember {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.FILL
            color = 0xEEFFCA28.toInt()
        }
    }
    val cursorPillTextPaint = remember(scaledDensity) {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = 0xFF0A0E14.toInt()
            textSize = 9.0f * scaledDensity
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
            textAlign = Paint.Align.CENTER
        }
    }
    val emptyHintPaint = remember(scaledDensity) {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = 0xFF78909C.toInt()
            textSize = 11.5f * scaledDensity
            typeface = Typeface.DEFAULT_BOLD
            textAlign = Paint.Align.CENTER
        }
    }

    // Updated refs for gesture handler so pointerInput never restarts mid-gesture
    val currentWindowSec by rememberUpdatedState(timeWindowSec)
    val currentYZoom by rememberUpdatedState(yZoomFactor)
    val onWindowCb by rememberUpdatedState(onTimeWindowChanged)
    val onYZoomCb by rememberUpdatedState(onYZoomChanged)
    val onPanCb by rememberUpdatedState(onPanDeltaSec)
    val onCursorCb by rememberUpdatedState(onCursorTapped)
    val onDoubleTapCb by rememberUpdatedState(onDoubleTapReset)

    val leftGutterPx = 46f * density
    val rightPadPx = 8f * density
    val topPadPx = 4f * density
    val bottomAxisPx = 20f * density
    val laneGapPx = 5f * density
    val legendBarH = 17f * density

    Canvas(
        modifier = modifier
            .fillMaxSize()
            .background(Color(0xFF080B10))
            .clearAndSetSemantics {}
            .pointerInput(leftGutterPx, rightPadPx) {
                var lastTapTimeMs = 0L
                val touchSlop = viewConfiguration.touchSlop
                awaitEachGesture {
                    val firstDown = awaitFirstDown(requireUnconsumed = false)
                    val downPos = firstDown.position
                    val downTimeMs = System.currentTimeMillis()
                    var prevSinglePos = downPos
                    var movedBeyondSlop = false
                    var wasMultiTouch = false
                    var prevSpanX = 0f
                    var prevSpanY = 0f
                    var prevSpanDist = 0f

                    val plotWidth = (size.width - leftGutterPx - rightPadPx).coerceAtLeast(1f)

                    while (true) {
                        val event = awaitPointerEvent()
                        val pressed = event.changes.filter { it.pressed }
                        if (pressed.isEmpty()) break

                        if (pressed.size >= 2) {
                            val p0 = pressed[0].position
                            val p1 = pressed[1].position
                            val spanX = abs(p1.x - p0.x)
                            val spanY = abs(p1.y - p0.y)
                            val spanDist = hypot(spanX.toDouble(), spanY.toDouble()).toFloat()

                            if (!wasMultiTouch) {
                                wasMultiTouch = true
                                movedBeyondSlop = true
                                prevSpanX = spanX
                                prevSpanY = spanY
                                prevSpanDist = spanDist
                            } else {
                                if (prevSpanX > 24f && spanX > 24f && spanX >= spanY * 0.55f) {
                                    val ratioX = prevSpanX / spanX
                                    val nextWin = (currentWindowSec * ratioX).coerceIn(2f, 120f)
                                    if (abs(nextWin - currentWindowSec) > 0.05f) {
                                        onWindowCb(nextWin)
                                    }
                                    prevSpanX = spanX
                                }
                                if (prevSpanY > 24f && spanY > 24f && spanY > spanX * 0.75f) {
                                    val ratioY = prevSpanY / spanY
                                    val nextYZoom = (currentYZoom * ratioY).coerceIn(0.15f, 8f)
                                    if (abs(nextYZoom - currentYZoom) > 0.01f) {
                                        onYZoomCb(nextYZoom)
                                    }
                                    prevSpanY = spanY
                                }
                                if (prevSpanDist > 24f && spanDist > 24f) {
                                    prevSpanDist = spanDist
                                }
                            }
                            pressed.forEach { if (it.positionChanged()) it.consume() }
                        } else if (!wasMultiTouch) {
                            val p = pressed[0]
                            val pos = p.position
                            val totalDrag = hypot(
                                (pos.x - downPos.x).toDouble(),
                                (pos.y - downPos.y).toDouble()
                            ).toFloat()
                            if (!movedBeyondSlop && totalDrag > touchSlop) {
                                movedBeyondSlop = true
                            }
                            if (movedBeyondSlop) {
                                val dx = pos.x - prevSinglePos.x
                                if (abs(dx) > 0.5f) {
                                    // Dragging right pulls older history into view (increases panOffsetSec)
                                    val deltaSec = (dx / plotWidth) * currentWindowSec.toDouble()
                                    onPanCb(deltaSec)
                                }
                                p.consume()
                            }
                            prevSinglePos = pos
                        }
                    }

                    if (!movedBeyondSlop && !wasMultiTouch) {
                        val nowMs = System.currentTimeMillis()
                        if (nowMs - downTimeMs < 350L) {
                            if (nowMs - lastTapTimeMs < 300L) {
                                lastTapTimeMs = 0L
                                onDoubleTapCb()
                            } else {
                                lastTapTimeMs = nowMs
                                if (downPos.x >= leftGutterPx && downPos.x <= size.width - rightPadPx) {
                                    val frac = ((downPos.x - leftGutterPx) / plotWidth).coerceIn(0f, 1f)
                                    onCursorCb(frac)
                                } else {
                                    onCursorCb(null)
                                }
                            }
                        }
                    }
                }
            }
            .graphicsLayer()
    ) {
        // Subscribe to 20 Hz tick strictly inside DrawScope (0 Compose recompositions)
        val tick = sampleTickState.value
        val nc = drawContext.canvas.nativeCanvas

        val canvasW = size.width
        val canvasH = size.height
        val plotLeft = leftGutterPx
        val plotRight = (canvasW - rightPadPx).coerceAtLeast(plotLeft + 20f)
        val plotWidth = (plotRight - plotLeft).coerceAtLeast(1f)
        val plotAreaTop = topPadPx
        val plotAreaBottom = (canvasH - bottomAxisPx).coerceAtLeast(plotAreaTop + 24f)
        val plotAreaH = plotAreaBottom - plotAreaTop

        if (lanes.isEmpty()) {
            nc.drawText(
                "Select signals from the sidebar or tap a preset (ACC / FCW / Sync / DSP)",
                canvasW * 0.5f,
                canvasH * 0.5f,
                emptyHintPaint
            )
            return@Canvas
        }

        // Acquire chronological sample arrays (frozen snapshot if paused, zero-GC scratch copy if live)
        val sampleCount: Int
        val tsArray: DoubleArray
        val chArrays: Array<FloatArray>
        if (isPaused && pausedSnapshot != null) {
            sampleCount = pausedSnapshot.count
            tsArray = pausedSnapshot.timestampsSec
            chArrays = pausedSnapshot.channels
        } else {
            sampleCount = ringBuffer.copyIntoScratch(liveScratch, activeChannelIndices)
            tsArray = liveScratch.timestampsSec
            chArrays = liveScratch.channels
        }

        // Keep tick referenced so SnapshotState read is never optimized away
        val latestTimeSec = if (sampleCount > 0) tsArray[sampleCount - 1] else (tick * 0.0)
        val oldestTimeSec = if (sampleCount > 0) tsArray[0] else latestTimeSec
        val maxPanSec = max(0.0, (latestTimeSec - oldestTimeSec) - (timeWindowSec * 0.1))
        val effectivePanSec = panOffsetSec.coerceIn(0.0, maxPanSec)
        val tEnd = latestTimeSec - effectivePanSec
        val tStart = tEnd - timeWindowSec.toDouble()

        val packedRange = SignalChartMath.findVisibleIndexRange(tsArray, sampleCount, tStart, tEnd)
        val startIdx = SignalChartMath.unpackStart(packedRange)
        val endIdx = SignalChartMath.unpackEnd(packedRange)

        // Resolve cursor sample index if measurement crosshair is active
        val cursorTimeSec = if (cursorFrac != null && sampleCount > 0) {
            tStart + cursorFrac.toDouble() * timeWindowSec.toDouble()
        } else null
        val cursorIdx = if (cursorTimeSec != null && sampleCount > 0) {
            findNearestIndex(tsArray, sampleCount, cursorTimeSec)
        } else -1

        // Divide vertical space evenly among lanes (preventing overflow past plotAreaBottom)
        val laneCount = lanes.size
        val totalGaps = laneGapPx * (laneCount - 1)
        val rawLaneH = (plotAreaH - totalGaps) / laneCount
        val laneH = rawLaneH.coerceAtLeast(22f * density)

        val xTickCount = 5
        val numBuckets = (plotWidth * 0.28f).toInt().coerceIn(48, min(240, decimationBuckets.size))
        // Raise decimation threshold to 1,200 visible samples (~60s @ 20 Hz) to avoid bucket-boundary aliasing in <=60s windows
        val useDecimation = sampleCount > 0 && (endIdx - startIdx + 1) > maxOf(1200, numBuckets * 3 / 2)
        val tickTextOffset = -(axisTextPaint.ascent() + axisTextPaint.descent()) * 0.5f

        for (laneIdx in 0 until laneCount) {
            val lane = lanes[laneIdx]
            val laneTop = plotAreaTop + laneIdx * (laneH + laneGapPx)
            if (laneTop >= plotAreaBottom - 18f * density) break
            val laneBottom = min(laneTop + laneH, plotAreaBottom)
            val graphTop = (laneTop + legendBarH + 2f * density).coerceAtMost(laneBottom - 8f * density)
            val graphBottom = (laneBottom - 3f * density).coerceAtLeast(graphTop + 6f * density)
            val graphH = (graphBottom - graphTop).coerceAtLeast(1f)

            // 1. Lane frame & legend header (no full-area fill to avoid 2x Mali-G52 pixel overdraw)
            rectF.set(plotLeft, laneTop, plotRight, laneBottom)
            nc.drawRect(rectF, borderPaint)

            rectF.set(plotLeft + 1f, laneTop + 1f, plotRight - 1f, laneTop + legendBarH)
            nc.drawRect(rectF, legendBarPaint)

            for (xi in 1 until xTickCount) {
                val gx = plotLeft + (xi.toFloat() / xTickCount) * plotWidth
                nc.drawLine(gx, graphTop, gx, graphBottom, gridPaint)
            }

            val bounds = if (lane.normalizedPercent) {
                SignalChartMath.AxisBounds(0f, 100f)
            } else {
                val base = when (yScaleMode) {
                    ChartYScaleMode.FIXED -> SignalChartMath.computeFixedBounds(lane.signals)
                    ChartYScaleMode.AUTO, ChartYScaleMode.MANUAL ->
                        SignalChartMath.computeAutoBounds(lane.signals, chArrays, startIdx, endIdx)
                }
                if (yScaleMode == ChartYScaleMode.MANUAL && abs(yZoomFactor - 1f) > 0.005f) {
                    val center = (base.minVal + base.maxVal) * 0.5f
                    val halfSpan = ((base.maxVal - base.minVal) * 0.5f * yZoomFactor).coerceAtLeast(0.25f)
                    SignalChartMath.AxisBounds(center - halfSpan, center + halfSpan)
                } else {
                    base
                }
            }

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

            val unitBaseline = laneTop + legendBarH - 4f * density
            nc.drawText(lane.unit, plotLeft - 5f * density, unitBaseline, unitTextPaint)

            for (tVal in yTicks) {
                val normY = ((tVal - bMin) / ySpan).coerceIn(0f, 1f)
                val py = graphBottom - normY * graphH
                val isZero = abs(tVal) < 1e-4f && bMin < 0f && bounds.maxVal > 0f
                nc.drawLine(plotLeft, py, plotRight, py, if (isZero) zeroLinePaint else gridPaint)
                if (py >= graphTop - 2f * density && py <= graphBottom + 2f * density) {
                    val label = formatAxisTick(tVal, lane.normalizedPercent)
                    nc.drawText(label, plotLeft - 5f * density, py + tickTextOffset, axisTextPaint)
                }
            }

            // Draw traces for each signal in this lane (clipped to graph rect)
            nc.save()
            nc.clipRect(plotLeft, graphTop - 1f, plotRight, graphBottom + 1f)

            if (sampleCount > 0 && startIdx <= endIdx) {
                for (sig in lane.signals) {
                    val values = chArrays[sig.ordinal]
                    tracePaint.color = sig.colorArgb
                    tracePath.reset()

                    // Per-signal bounds for normalized % overlay mode
                    val sigMin: Float
                    val sigSpan: Float
                    if (lane.normalizedPercent) {
                        val sb = if (yScaleMode == ChartYScaleMode.FIXED) {
                            SignalChartMath.AxisBounds(sig.defaultMin, sig.defaultMax)
                        } else {
                            SignalChartMath.computeAutoBounds(listOf(sig), chArrays, startIdx, endIdx)
                        }
                        sigMin = sb.minVal
                        sigSpan = (sb.maxVal - sb.minVal).coerceAtLeast(1e-4f)
                    } else {
                        sigMin = bMin
                        sigSpan = ySpan
                    }

                    if (useDecimation && !sig.isStepSignal) {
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
                        for (b in 0 until activeB) {
                            val bucket = decimationBuckets[b]
                            if (!bucket.hasData) {
                                if (bucket.hasNaN) {
                                    started = false
                                }
                                continue
                            }
                            if (bucket.hasNaN) {
                                started = false
                            }
                            val x = bucket.xPx
                            val yFirst = graphBottom - ((bucket.firstVal - sigMin) / sigSpan) * graphH
                            val yMin = graphBottom - ((bucket.minVal - sigMin) / sigSpan) * graphH
                            val yMax = graphBottom - ((bucket.maxVal - sigMin) / sigSpan) * graphH
                            val yLast = graphBottom - ((bucket.lastVal - sigMin) / sigSpan) * graphH
                            if (!started) {
                                tracePath.moveTo(x, yFirst)
                                started = true
                            } else {
                                tracePath.lineTo(x, yFirst)
                            }
                            if (abs(yMax - yMin) > 0.5f) {
                                tracePath.lineTo(x, yMax)
                                tracePath.lineTo(x, yMin)
                            }
                            tracePath.lineTo(x, yLast)
                        }
                    } else {
                        var started = false
                        var prevY = 0f
                        val hiIdx = min(endIdx, min(tsArray.size, values.size) - 1)
                        for (i in startIdx..hiIdx) {
                            val v = values[i]
                            if (!v.isFinite()) {
                                started = false
                                continue
                            }
                            val normX = ((tsArray[i] - tStart) / timeWindowSec.toDouble()).toFloat()
                            val x = plotLeft + normX * plotWidth
                            val y = graphBottom - ((v - sigMin) / sigSpan) * graphH
                            if (!started) {
                                tracePath.moveTo(x, y)
                                started = true
                            } else {
                                if (sig.isStepSignal) {
                                    tracePath.lineTo(x, prevY)
                                }
                                tracePath.lineTo(x, y)
                            }
                            prevY = y
                        }
                    }

                    nc.drawPath(tracePath, tracePaint)

                    // Highlight active cursor sample dot right on the trace
                    if (cursorIdx in 0 until sampleCount) {
                        val cv = values[cursorIdx]
                        if (cv.isFinite()) {
                            val normX = ((tsArray[cursorIdx] - tStart) / timeWindowSec.toDouble()).toFloat()
                            if (normX in 0f..1f) {
                                val cx = plotLeft + normX * plotWidth
                                val cy = graphBottom - ((cv - sigMin) / sigSpan) * graphH
                                dotPaint.color = sig.colorArgb
                                nc.drawCircle(cx, cy, 3.6f * density, dotPaint)
                                dotPaint.color = 0xFFFFFFFF.toInt()
                                nc.drawCircle(cx, cy, 1.5f * density, dotPaint)
                            }
                        }
                    }
                }
            }
            nc.restore()

            // Inline Lane Legend (Signal color dot + name + current/cursor value + min/max)
            val legendBaseline = laneTop + legendBarH - 4f * density
            var cursorX = plotLeft + 6f * density
            val readoutIdx = if (cursorIdx in 0 until sampleCount) cursorIdx else sampleCount - 1

            nc.save()
            nc.clipRect(plotLeft + 2f, laneTop, plotRight - 2f, laneTop + legendBarH)

            for (sig in lane.signals) {
                val v = if (readoutIdx in 0 until sampleCount) chArrays[sig.ordinal][readoutIdx] else Float.NaN
                val valStr = formatSignalValue(v, sig.decimals)
                val nameStr = if (lane.signals.size == 1) sig.displayName else sig.shortName
                val entryText = if (lane.normalizedPercent) {
                    "$nameStr:$valStr${sig.unit}"
                } else {
                    "$nameStr:$valStr"
                }

                dotPaint.color = sig.colorArgb
                nc.drawCircle(cursorX + 3.5f * density, laneTop + legendBarH * 0.5f, 3.2f * density, dotPaint)
                cursorX += 9.5f * density

                legendTextPaint.color = 0xFFECEFF1.toInt()
                nc.drawText(entryText, cursorX, legendBaseline, legendTextPaint)
                cursorX += legendTextPaint.measureText(entryText) + 10f * density
                if (cursorX > plotRight - 20f * density) break
            }

            // Right-aligned visible window min/max stats when single-signal lane has space
            if (lane.signals.size == 1 && sampleCount > 0 && startIdx <= endIdx && cursorX < plotRight - 96f * density) {
                val sig = lane.signals[0]
                val ch = chArrays[sig.ordinal]
                var wMin = Float.POSITIVE_INFINITY
                var wMax = Float.NEGATIVE_INFINITY
                val hi = min(endIdx, ch.size - 1)
                for (i in startIdx..hi) {
                    val v = ch[i]
                    if (v.isFinite()) {
                        if (v < wMin) wMin = v
                        if (v > wMax) wMax = v
                    }
                }
                if (wMin.isFinite() && wMax.isFinite()) {
                    val statsStr = "min:${formatSignalValue(wMin, sig.decimals)} max:${formatSignalValue(wMax, sig.decimals)}"
                    nc.drawText(statsStr, plotRight - 6f * density, legendBaseline, legendSubTextPaint)
                }
            }
            nc.restore()
        }

        // 3. Bottom X-Axis Relative Time Labels
        val xAxisBaseline = canvasH - 5f * density
        for (xi in 0..xTickCount) {
            val frac = xi.toFloat() / xTickCount
            val gx = plotLeft + frac * plotWidth
            val relSec = (tStart + frac * timeWindowSec.toDouble()) - latestTimeSec
            val label = if (abs(relSec) < 0.05) {
                if (effectivePanSec > 0.05) "${formatSignalValue(relSec.toFloat(), 1)}s" else "0.0s"
            } else if (timeWindowSec >= 20f) {
                "${formatSignalValue(relSec.toFloat(), 0)}s"
            } else {
                "${formatSignalValue(relSec.toFloat(), 1)}s"
            }
            xAxisTextPaint.textAlign = when (xi) {
                0 -> Paint.Align.LEFT
                xTickCount -> Paint.Align.RIGHT
                else -> Paint.Align.CENTER
            }
            nc.drawText(label, gx, xAxisBaseline, xAxisTextPaint)
        }

        // 7. Synchronized Measurement Crosshair Cursor across all lanes
        if (cursorFrac != null && sampleCount > 0) {
            val cx = if (cursorIdx in 0 until sampleCount) {
                val normX = ((tsArray[cursorIdx] - tStart) / timeWindowSec.toDouble()).toFloat().coerceIn(0f, 1f)
                plotLeft + normX * plotWidth
            } else {
                plotLeft + cursorFrac * plotWidth
            }
            nc.drawLine(cx, plotAreaTop, cx, plotAreaBottom, cursorLinePaint)

            val relSec = if (cursorIdx in 0 until sampleCount) {
                tsArray[cursorIdx] - latestTimeSec
            } else {
                (tStart + cursorFrac * timeWindowSec.toDouble()) - latestTimeSec
            }
            val pillLabel = String.format(Locale.US, "t=%.2fs", relSec)
            val pillW = cursorPillTextPaint.measureText(pillLabel) + 10f * density
            val pillH = 14f * density
            val pillLeft = (cx - pillW * 0.5f).coerceIn(plotLeft, plotRight - pillW)
            val pillTop = plotAreaBottom + 2f * density
            rectF.set(pillLeft, pillTop, pillLeft + pillW, pillTop + pillH)
            nc.drawRoundRect(rectF, 3f * density, 3f * density, cursorPillBgPaint)
            val pillBaseline = pillTop + pillH * 0.5f - (cursorPillTextPaint.ascent() + cursorPillTextPaint.descent()) * 0.5f
            nc.drawText(pillLabel, pillLeft + pillW * 0.5f, pillBaseline, cursorPillTextPaint)
        }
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

private fun formatAxisTick(value: Float, isPercent: Boolean): String {
    if (isPercent) return "${value.toInt()}%"
    val av = abs(value)
    return when {
        abs(value - value.toInt()) < 0.01f && av < 10000f -> value.toInt().toString()
        av >= 100f -> String.format(Locale.US, "%.0f", value)
        av >= 10f -> String.format(Locale.US, "%.1f", value)
        else -> String.format(Locale.US, "%.2f", value)
    }
}

internal fun formatSignalValue(value: Float, decimals: Int): String {
    if (!value.isFinite()) return "--"
    if (decimals == 0) {
        return value.roundToInt().toString()
    }
    if (abs(value) >= 100_000f) {
        return String.format(Locale.US, "%.1f", value)
    }
    val scale = if (decimals == 1) 10 else 100
    val scaled = (value * scale).roundToInt()
    val neg = scaled < 0
    val absScaled = abs(scaled)
    val whole = absScaled / scale
    val frac = absScaled % scale
    return buildString(8) {
        if (neg && absScaled > 0) append('-')
        append(whole)
        append('.')
        if (decimals == 2 && frac < 10) append('0')
        append(frac)
    }
}
