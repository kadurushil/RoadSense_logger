package com.bajajauto.roadsense.chart

import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.log10
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow

/**
 * Immutable chronological snapshot of the chart ring buffer, used for PAUSE / history scrubbing
 * without blocking or mutating the live 20 Hz writer.
 */
class SignalChartSnapshot(
    val count: Int,
    val timestampsSec: DoubleArray,
    val channels: Array<FloatArray>
) {
    val latestTimestampSec: Double
        get() = if (count > 0) timestampsSec[count - 1] else 0.0

    val oldestTimestampSec: Double
        get() = if (count > 0) timestampsSec[0] else 0.0

    /**
     * Binary-searches for the sample index closest to [targetTimeSec]. Returns -1 if empty.
     */
    fun findNearestIndex(targetTimeSec: Double): Int {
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
}

/**
 * Reusable destination buffer for zero-allocation live frame reads from [SignalChartRingBuffer].
 */
class ChartReadScratch(
    val capacity: Int = SignalChartRingBuffer.DEFAULT_CAPACITY,
    val channelCount: Int = ChartSignal.COUNT
) {
    val timestampsSec = DoubleArray(capacity)
    val channels = Array(channelCount) { FloatArray(capacity) }
    var count: Int = 0
}

/**
 * Pre-allocated circular buffer storing 2 minutes (2,400 samples @ 20 Hz) of synchronized
 * multi-sensor telemetry using primitive arrays (~320 KB total, zero GC allocation per append).
 */
class SignalChartRingBuffer(
    val capacity: Int = DEFAULT_CAPACITY,
    val channelCount: Int = ChartSignal.COUNT
) {
    companion object {
        const val DEFAULT_CAPACITY = 2400 // 120 seconds @ 20 Hz
    }

    private val lock = Any()
    private val timestampsSec = DoubleArray(capacity)
    private val channels = Array(channelCount) { FloatArray(capacity) { Float.NaN } }
    private var writeIndex = 0
    private var sampleCount = 0

    val size: Int
        get() = synchronized(lock) { sampleCount }

    /**
     * Appends one synchronized multi-signal sample at [timestampSec]. O(channelCount), 0 heap allocs.
     */
    fun append(timestampSec: Double, values: FloatArray) {
        synchronized(lock) {
            val idx = writeIndex
            timestampsSec[idx] = timestampSec
            val n = min(channelCount, values.size)
            for (c in 0 until n) {
                channels[c][idx] = values[c]
            }
            for (c in n until channelCount) {
                channels[c][idx] = Float.NaN
            }
            writeIndex = (idx + 1) % capacity
            if (sampleCount < capacity) {
                sampleCount++
            }
        }
    }

    /**
     * Clears all stored samples without reallocating backing arrays.
     */
    fun clear() {
        synchronized(lock) {
            writeIndex = 0
            sampleCount = 0
            timestampsSec.fill(0.0)
            for (c in 0 until channelCount) {
                channels[c].fill(Float.NaN)
            }
        }
    }

    /**
     * Copies chronological samples for [activeChannelIndices] into caller-owned [scratch]
     * with zero heap allocation on the render path.
     */
    fun copyIntoScratch(scratch: ChartReadScratch, activeChannelIndices: IntArray): Int {
        synchronized(lock) {
            val n = min(sampleCount, scratch.capacity)
            scratch.count = n
            if (n <= 0) return 0

            val start = if (sampleCount < capacity) 0 else writeIndex
            val firstLen = min(n, capacity - start)
            val secondLen = n - firstLen

            System.arraycopy(timestampsSec, start, scratch.timestampsSec, 0, firstLen)
            if (secondLen > 0) {
                System.arraycopy(timestampsSec, 0, scratch.timestampsSec, firstLen, secondLen)
            }

            for (i in activeChannelIndices.indices) {
                val ch = activeChannelIndices[i]
                if (ch !in 0 until channelCount) continue
                val src = channels[ch]
                val dst = scratch.channels[ch]
                System.arraycopy(src, start, dst, 0, firstLen)
                if (secondLen > 0) {
                    System.arraycopy(src, 0, dst, firstLen, secondLen)
                }
            }
            return n
        }
    }

    /**
     * Creates an independent immutable snapshot of the entire buffer (invoked on PAUSE / history scrub).
     */
    fun freezeSnapshot(): SignalChartSnapshot {
        synchronized(lock) {
            val n = sampleCount
            val outTs = DoubleArray(n)
            val outChannels = Array(channelCount) { FloatArray(n) }
            if (n > 0) {
                val start = if (sampleCount < capacity) 0 else writeIndex
                val firstLen = min(n, capacity - start)
                val secondLen = n - firstLen

                System.arraycopy(timestampsSec, start, outTs, 0, firstLen)
                if (secondLen > 0) {
                    System.arraycopy(timestampsSec, 0, outTs, firstLen, secondLen)
                }
                for (c in 0 until channelCount) {
                    System.arraycopy(channels[c], start, outChannels[c], 0, firstLen)
                    if (secondLen > 0) {
                        System.arraycopy(channels[c], 0, outChannels[c], firstLen, secondLen)
                    }
                }
            }
            return SignalChartSnapshot(n, outTs, outChannels)
        }
    }
}

/**
 * Pure math utilities for axis auto-ranging, nice-number tick selection, lane grouping,
 * and peak-preserving min-max column decimation.
 */
object SignalChartMath {

    data class AxisBounds(val minVal: Float, val maxVal: Float)

    data class ChartLaneSpec(
        val title: String,
        val unit: String,
        val signals: List<ChartSignal>,
        val normalizedPercent: Boolean = false
    )

    /**
     * Groups [selectedSignals] into synchronized lanes according to [layoutMode].
     */
    fun buildLanes(
        selectedSignals: List<ChartSignal>,
        layoutMode: ChartLayoutMode
    ): List<ChartLaneSpec> {
        if (selectedSignals.isEmpty()) return emptyList()
        return when (layoutMode) {
            ChartLayoutMode.STACKED -> selectedSignals.map { sig ->
                ChartLaneSpec(
                    title = sig.displayName,
                    unit = sig.unit,
                    signals = listOf(sig),
                    normalizedPercent = false
                )
            }
            ChartLayoutMode.GROUPED_BY_UNIT -> {
                val grouped = LinkedHashMap<String, MutableList<ChartSignal>>()
                for (sig in selectedSignals) {
                    grouped.getOrPut(sig.unit) { mutableListOf() }.add(sig)
                }
                grouped.entries.map { (unit, sigs) ->
                    val title = if (sigs.size == 1) sigs[0].displayName else sigs.joinToString(" · ") { it.shortName }
                    ChartLaneSpec(
                        title = title,
                        unit = unit,
                        signals = sigs,
                        normalizedPercent = false
                    )
                }
            }
            ChartLayoutMode.OVERLAY -> {
                val uniqueUnits = selectedSignals.map { it.unit }.distinct()
                val sameUnit = uniqueUnits.size == 1
                listOf(
                    ChartLaneSpec(
                        title = selectedSignals.joinToString(" · ") { it.shortName },
                        unit = if (sameUnit) uniqueUnits[0] else "%",
                        signals = selectedSignals,
                        normalizedPercent = !sameUnit
                    )
                )
            }
        }
    }

    /**
     * Computes auto-scaled Y-axis bounds across [signals] within `[startIdx, endIdx]` inclusive,
     * applying 10% headroom and a sensible minimum span so constant traces never jitter or collapse.
     */
    fun computeAutoBounds(
        signals: List<ChartSignal>,
        channels: Array<FloatArray>,
        startIdx: Int,
        endIdx: Int
    ): AxisBounds {
        var dataMin = Float.POSITIVE_INFINITY
        var dataMax = Float.NEGATIVE_INFINITY

        if (startIdx <= endIdx && startIdx >= 0) {
            for (s in signals.indices) {
                val ch = channels[signals[s].ordinal]
                val hi = min(endIdx, ch.size - 1)
                for (i in startIdx..hi) {
                    val v = ch[i]
                    if (v.isFinite()) {
                        if (v < dataMin) dataMin = v
                        if (v > dataMax) dataMax = v
                    }
                }
            }
        }

        if (!dataMin.isFinite() || !dataMax.isFinite()) {
            return computeFixedBounds(signals)
        }

        val allStep = signals.all { it.isStepSignal }
        if (allStep) {
            val lo = min(dataMin, signals.minOf { it.defaultMin })
            val hi = max(dataMax, signals.maxOf { it.defaultMax })
            val pad = max(0.25f, (hi - lo) * 0.12f)
            return AxisBounds(lo - pad, hi + pad)
        }

        val rawSpan = dataMax - dataMin
        val defaultSpan = signals.maxOf { it.defaultMax - it.defaultMin }.coerceAtLeast(1f)
        val minSpan = (defaultSpan * 0.04f).coerceAtLeast(0.5f)
        return if (rawSpan < minSpan) {
            val center = (dataMin + dataMax) * 0.5f
            AxisBounds(center - minSpan * 0.5f, center + minSpan * 0.5f)
        } else {
            val pad = rawSpan * 0.12f
            AxisBounds(dataMin - pad, dataMax + pad)
        }
    }

    /**
     * Computes union of engineering default bounds for [signals].
     */
    fun computeFixedBounds(signals: List<ChartSignal>): AxisBounds {
        if (signals.isEmpty()) return AxisBounds(0f, 1f)
        var lo = Float.POSITIVE_INFINITY
        var hi = Float.NEGATIVE_INFINITY
        for (sig in signals) {
            if (sig.defaultMin < lo) lo = sig.defaultMin
            if (sig.defaultMax > hi) hi = sig.defaultMax
        }
        if (hi <= lo) hi = lo + 1f
        return AxisBounds(lo, hi)
    }

    /**
     * Generates clean human-readable tick marks (1-2-5 sequence) covering `[minVal, maxVal]`.
     */
    fun computeNiceAxisTicks(minVal: Float, maxVal: Float, targetTicks: Int = 4): FloatArray {
        val span = (maxVal - minVal).toDouble()
        if (!span.isFinite() || span <= 1e-6) {
            return floatArrayOf(minVal)
        }
        val roughStep = span / max(1, targetTicks - 1)
        val magnitude = 10.0.pow(floor(log10(roughStep)))
        val norm = roughStep / magnitude
        val niceStep = when {
            norm <= 1.2 -> 1.0 * magnitude
            norm <= 2.5 -> 2.0 * magnitude
            norm <= 6.0 -> 5.0 * magnitude
            else -> 10.0 * magnitude
        }
        val firstTick = ceil(minVal.toDouble() / niceStep) * niceStep
        val lastTick = floor(maxVal.toDouble() / niceStep) * niceStep
        if (lastTick < firstTick) {
            return floatArrayOf(minVal, maxVal)
        }
        val count = ((lastTick - firstTick) / niceStep).toInt().coerceIn(0, 16) + 1
        val ticks = FloatArray(count)
        for (i in 0 until count) {
            val v = firstTick + i * niceStep
            ticks[i] = if (kotlin.math.abs(v) < niceStep * 1e-4) 0f else v.toFloat()
        }
        return ticks
    }

    /**
     * Bucket entry produced by peak-preserving min-max column decimation.
     * Each bucket covers one horizontal pixel column and stores the first, min, max, and last
     * finite sample values so 1-frame spikes (e.g. FCW pulses) are never lost when zoomed out.
     */
    class ColumnBucket {
        var hasData: Boolean = false
        var hasNaN: Boolean = false
        var xPx: Float = 0f
        var minVal: Float = Float.POSITIVE_INFINITY
        var maxVal: Float = Float.NEGATIVE_INFINITY
        var firstVal: Float = Float.NaN
        var lastVal: Float = Float.NaN

        fun reset() {
            hasData = false
            hasNaN = false
            minVal = Float.POSITIVE_INFINITY
            maxVal = Float.NEGATIVE_INFINITY
            firstVal = Float.NaN
            lastVal = Float.NaN
        }
    }

    /**
     * Populates caller-owned [buckets] (up to [numBuckets] columns) for samples in `[startIdx, endIdx]`
     * mapped across time range `[tStart, tEnd]` and pixel range `[plotLeft, plotLeft + plotWidth]`.
     * Returns the number of buckets written (`<= numBuckets`). Zero heap allocation.
     */
    fun decimateMinMax(
        timestampsSec: DoubleArray,
        values: FloatArray,
        startIdx: Int,
        endIdx: Int,
        tStart: Double,
        tEnd: Double,
        plotLeft: Float,
        plotWidth: Float,
        buckets: Array<ColumnBucket>,
        numBuckets: Int
    ): Int {
        val activeBuckets = numBuckets.coerceIn(1, buckets.size)
        for (b in 0 until activeBuckets) {
            buckets[b].reset()
        }
        val tSpan = tEnd - tStart
        if (tSpan <= 1e-6 || startIdx > endIdx || startIdx < 0) return activeBuckets

        val hiIdx = min(endIdx, min(timestampsSec.size, values.size) - 1)
        val colWidth = plotWidth / activeBuckets.toFloat()

        for (i in startIdx..hiIdx) {
            val normX = ((timestampsSec[i] - tStart) / tSpan).toFloat()
            if (normX < 0f || normX > 1f) continue
            val bIdx = (normX * activeBuckets).toInt().coerceIn(0, activeBuckets - 1)
            val bucket = buckets[bIdx]
            val v = values[i]
            if (!v.isFinite()) {
                bucket.hasNaN = true
                continue
            }
            if (!bucket.hasData) {
                bucket.hasData = true
                bucket.xPx = plotLeft + (bIdx + 0.5f) * colWidth
                bucket.firstVal = v
                bucket.minVal = v
                bucket.maxVal = v
                bucket.lastVal = v
            } else {
                if (v < bucket.minVal) bucket.minVal = v
                if (v > bucket.maxVal) bucket.maxVal = v
                bucket.lastVal = v
            }
        }
        return activeBuckets
    }

    /**
     * Finds the inclusive index range `[startIdx, endIdx]` of samples overlapping `[tStart, tEnd]`,
     * including 1 sample before `tStart` and 1 sample after `tEnd` when available so line segments
     * extend cleanly to the viewport edges.
     */
    fun findVisibleIndexRange(
        timestampsSec: DoubleArray,
        count: Int,
        tStart: Double,
        tEnd: Double
    ): Long {
        if (count <= 0) return packRange(0, -1)
        var lo = 0
        var hi = count - 1
        while (lo < hi) {
            val mid = (lo + hi) ushr 1
            if (timestampsSec[mid] < tStart) lo = mid + 1 else hi = mid
        }
        val startIdx = (lo - 1).coerceAtLeast(0)

        lo = startIdx
        hi = count - 1
        while (lo < hi) {
            val mid = (lo + hi + 1) ushr 1
            if (timestampsSec[mid] <= tEnd) lo = mid else hi = mid - 1
        }
        val endIdx = (lo + 1).coerceAtMost(count - 1)
        return packRange(startIdx, endIdx)
    }

    fun packRange(start: Int, end: Int): Long =
        (start.toLong() shl 32) or (end.toLong() and 0xFFFFFFFFL)

    fun unpackStart(packed: Long): Int = (packed shr 32).toInt()
    fun unpackEnd(packed: Long): Int = packed.toInt()
}
