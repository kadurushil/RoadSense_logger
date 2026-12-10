package com.bajajauto.roadsense.chart

import com.bajajauto.roadsense.gnss.GnssFix
import com.bajajauto.roadsense.imu.ImuTelemetryState
import com.bajajauto.roadsense.models.RadarAccTarget
import com.bajajauto.roadsense.models.RadarBsdAlert
import com.bajajauto.roadsense.models.RadarCanInputs
import com.bajajauto.roadsense.models.RadarCanOutputs
import com.bajajauto.roadsense.models.RadarFcwAlert
import com.bajajauto.roadsense.models.RadarFrame
import com.bajajauto.roadsense.models.RadarHeader
import com.bajajauto.roadsense.models.RadarPoint
import com.bajajauto.roadsense.models.RadarTrack
import com.bajajauto.roadsense.models.RadarTrackerDiagnostics
import com.bajajauto.roadsense.models.RawRadarPacket
import com.bajajauto.roadsense.ui.components.gl.BevGlyphAtlasMetrics
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SignalChartRingBufferTest {

    @Test
    fun ringBufferWrapsAroundAndPreservesChronologicalOrder() {
        val buf = SignalChartRingBuffer(capacity = 8, channelCount = 2)
        val scratch = ChartReadScratch(capacity = 8, channelCount = 2)
        val row = FloatArray(2)

        for (i in 0 until 13) {
            row[0] = i.toFloat() * 10f
            row[1] = -i.toFloat()
            buf.append(timestampSec = i * 0.05, values = row)
        }

        assertEquals(8, buf.size)
        val n = buf.copyIntoScratch(scratch, intArrayOf(0, 1))
        assertEquals(8, n)
        // Oldest remaining sample should be i = 5, newest i = 12
        assertEquals(5 * 0.05, scratch.timestampsSec[0], 1e-6)
        assertEquals(12 * 0.05, scratch.timestampsSec[7], 1e-6)
        assertEquals(50f, scratch.channels[0][0], 1e-4f)
        assertEquals(120f, scratch.channels[0][7], 1e-4f)
        assertEquals(-5f, scratch.channels[1][0], 1e-4f)
        assertEquals(-12f, scratch.channels[1][7], 1e-4f)

        val snap = buf.freezeSnapshot()
        assertEquals(8, snap.count)
        assertEquals(50f, snap.channels[0][0], 1e-4f)
        assertEquals(120f, snap.channels[0][7], 1e-4f)
        assertEquals(3, snap.findNearestIndex(8 * 0.05 + 0.01))

        buf.clear()
        assertEquals(0, buf.size)
    }

    @Test
    fun signalExtractorMapsAllSubsystemsAndSanitizesMissingOrInfiniteValues() {
        val out = FloatArray(ChartSignal.COUNT)

        // All null -> every channel must be NaN
        ChartSignalExtractor.extractInto(out, frame = null, imu = null, gnss = null)
        for (v in out) {
            assertTrue(v.isNaN())
        }

        val header = RadarHeader(
            version = 1L,
            totalPacketLen = 128,
            platform = 0xA1843L,
            frameNumber = 42L,
            timeCpuCycles = 1000L,
            numDetectedObj = 2,
            numTLVs = 6,
            subFrameNumber = 0
        )
        val raw = RawRadarPacket(
            header = header,
            payload = ByteArray(16),
            hostTimestampNs = 1_000_000_000L,
            wallClockTimestampMs = 1_700_000_000_000L
        )
        val frame = RadarFrame(
            header = header,
            points = listOf(
                RadarPoint(0.2f, 12.0f, 0.0f, -2.5f, 15f),
                RadarPoint(5.0f, 20.0f, 0.0f, 0.0f, 12f)
            ),
            tracks = listOf(
                // Out-of-corridor closer target (should be ignored for INPATH)
                RadarTrack(tid = 1, x = 4.5f, y = 8.0f, vx = 0f, vy = -1.0f, xSize = 1.5f, ySize = 3.0f, state = 3),
                // Dead track (should be ignored)
                RadarTrack(tid = 2, x = 0.0f, y = 6.0f, vx = 0f, vy = -5.0f, xSize = 1.5f, ySize = 3.0f, state = 5),
                // Valid in-path closer target
                RadarTrack(tid = 3, x = -0.8f, y = 18.5f, vx = 0.1f, vy = -3.4f, xSize = 1.6f, ySize = 3.5f, state = 3),
                // Farther valid in-path target
                RadarTrack(tid = 4, x = 0.5f, y = 42.0f, vx = 0f, vy = -1.2f, xSize = 1.8f, ySize = 4.0f, state = 3)
            ),
            diagnostics = RadarTrackerDiagnostics(
                numInliers = 64,
                ransacSuccessful = true,
                motionState = 1,
                filteredVxIir = 0.2f,
                filteredVyIir = 10.0f, // 36.0 km/h
                egoEkfVy = 12.5f,      // 45.0 km/h
                egoEkfVx = 0.1f,
                egoEkfAx = 0.0f,
                egoEkfAy = 1.4f,
                egoEkfYawRate = 0.17453292f, // ~10.0 deg/s
                roadBoundaryLeftX = -4.0f,
                roadBoundaryRightX = 4.0f,
                axDynamics = 1.2f,
                trackerProcTimeUs = 4500, // 4.5 ms
                imuStuckFlag = false
            ),
            canInputs = RadarCanInputs(
                speedKmph = 46.2f,
                yawRateRadps = 0.17453292f, // ~10.0 deg/s
                pitchRateRadps = 0f,
                rollRateRadps = 0f,
                accelXMps2 = 1.5f,
                accelYMps2 = -0.3f,
                accelAvgMps2 = 1.4f,
                roadGradeDeg = 2.5f,
                motorTorqueNm = 35.0f,
                rollCfDeg = 0f,
                yawCfDeg = 0f,
                timestampMs = 1000L,
                gear = 2,
                brakeStatus = 1,
                motionState = 0,
                isVcuCanValid = true,
                imuStuckFlag = false,
                accelPedalPct = 37
            ),
            canOutputs = RadarCanOutputs(
                fcw = RadarFcwAlert(stage = 2, trackId = 3, ttcSec = Float.POSITIVE_INFINITY, targetY = 18.5f, targetX = -0.8f, targetVy = -3.4f, targetVx = 0f),
                bsd = RadarBsdAlert(leftActive = true, rightActive = false, warningLevel = 1, approachTtcSec = 3.2f),
                acc = RadarAccTarget(poiId = 3, targetY = 18.5f, targetX = -0.8f, targetVy = -3.4f, ttiSec = 4.25f, vSafeMps = 10.0f, adasFsmState = 2)
            ),
            rawPacket = raw
        )
        val imu = ImuTelemetryState(
            linearAccel = floatArrayOf(0.8f, -0.4f, 0.1f, 0.9f),
            gyroRates = floatArrayOf(1.0f, 2.0f, 10.2f),
            pitchDeg = -3.5f,
            rollDeg = 1.2f,
            isMonitoring = true,
            lastUpdateMonoNs = 100L
        )
        val gnss = GnssFix(
            latitude = 18.6,
            longitude = 73.8,
            speedMps = 12.5f, // 45.0 km/h
            accuracyMeters = 3.8f,
            elapsedRealtimeNs = 100L,
            utcTimeMs = 1_700_000_000_000L
        )

        ChartSignalExtractor.extractInto(out, frame, imu, gnss)

        assertEquals(18.5f, out[ChartSignal.INPATH_Y.ordinal], 1e-3f)
        assertEquals(-3.4f, out[ChartSignal.INPATH_VY.ordinal], 1e-3f)
        assertEquals(46.2f, out[ChartSignal.CAN_SPEED.ordinal], 1e-3f)
        assertEquals(45.0f, out[ChartSignal.EKF_SPEED.ordinal], 1e-3f)
        assertEquals(45.0f, out[ChartSignal.GNSS_SPEED.ordinal], 1e-3f)
        assertEquals(36.0f, out[ChartSignal.ACC_VSAFE.ordinal], 1e-3f)
        assertEquals(10.0f, out[ChartSignal.CAN_YAWRATE.ordinal], 0.05f)
        assertEquals(10.0f, out[ChartSignal.EKF_YAWRATE.ordinal], 0.05f)
        assertEquals(10.2f, out[ChartSignal.IMU_GYRO_Z.ordinal], 1e-3f)
        assertEquals(4.5f, out[ChartSignal.DSP_TIME_MS.ordinal], 1e-3f)
        assertEquals(64f, out[ChartSignal.RANSAC_INLIERS.ordinal], 1e-3f)
        assertEquals(2f, out[ChartSignal.POINTS_CNT.ordinal], 1e-3f)
        assertEquals(4f, out[ChartSignal.TRACKS_CNT.ordinal], 1e-3f)
        assertEquals(2f, out[ChartSignal.FCW_STAGE.ordinal], 1e-3f)
        assertEquals(4.25f, out[ChartSignal.ACC_TTI.ordinal], 1e-3f)
        assertEquals(37f, out[ChartSignal.CAN_ACCEL_PEDAL.ordinal], 1e-3f)
        // Infinite FCW TTC must be sanitized to NaN so Y-axis auto-range doesn't explode
        assertTrue(out[ChartSignal.FCW_TTC.ordinal].isNaN())
    }

    @Test
    fun buildLanesGroupsByUnitStacksAndOverlaysProperly() {
        val signals = listOf(
            ChartSignal.CAN_SPEED,   // km/h
            ChartSignal.EKF_SPEED,   // km/h
            ChartSignal.ACC_RANGE_Y, // m
            ChartSignal.IMU_GYRO_Z   // deg/s
        )

        val unitLanes = SignalChartMath.buildLanes(signals, ChartLayoutMode.GROUPED_BY_UNIT)
        assertEquals(3, unitLanes.size)
        assertEquals("km/h", unitLanes[0].unit)
        assertEquals(2, unitLanes[0].signals.size)
        assertEquals("m", unitLanes[1].unit)
        assertEquals("deg/s", unitLanes[2].unit)

        val stackedLanes = SignalChartMath.buildLanes(signals, ChartLayoutMode.STACKED)
        assertEquals(4, stackedLanes.size)

        val mixedOverlay = SignalChartMath.buildLanes(signals, ChartLayoutMode.OVERLAY)
        assertEquals(1, mixedOverlay.size)
        assertTrue(mixedOverlay[0].normalizedPercent)
        assertEquals("%", mixedOverlay[0].unit)

        val sameUnitOverlay = SignalChartMath.buildLanes(
            listOf(ChartSignal.CAN_SPEED, ChartSignal.EKF_SPEED, ChartSignal.GNSS_SPEED),
            ChartLayoutMode.OVERLAY
        )
        assertEquals(1, sameUnitOverlay.size)
        assertFalse(sameUnitOverlay[0].normalizedPercent)
        assertEquals("km/h", sameUnitOverlay[0].unit)
    }

    @Test
    fun decimateMinMaxPreservesSingleSampleImpulseSpike() {
        val n = 2400
        val ts = DoubleArray(n) { it * 0.05 } // 0..119.95s
        val vals = FloatArray(n) { 10f }
        // Inject a sharp single-sample impulse spike at sample 1234
        vals[1234] = 95f

        val buckets = Array(200) { SignalChartMath.ColumnBucket() }
        val active = SignalChartMath.decimateMinMax(
            timestampsSec = ts,
            values = vals,
            startIdx = 0,
            endIdx = n - 1,
            tStart = 0.0,
            tEnd = 120.0,
            plotLeft = 50f,
            plotWidth = 600f,
            buckets = buckets,
            numBuckets = 200
        )

        assertEquals(200, active)
        var foundPeak = false
        for (b in 0 until active) {
            if (buckets[b].hasData && buckets[b].maxVal >= 94.9f) {
                foundPeak = true
                assertEquals(10f, buckets[b].minVal, 1e-3f)
            }
        }
        assertTrue("Single-sample spike must be preserved after min-max decimation", foundPeak)
    }

    @Test
    fun decimateMinMaxDistinguishesEmptyBucketsFromNaNGaps() {
        val ts = doubleArrayOf(0.0, 2.0, 4.0, 6.0, 8.0)
        val vals = floatArrayOf(10f, 20f, Float.NaN, 30f, 40f)
        val buckets = Array(10) { SignalChartMath.ColumnBucket() }

        SignalChartMath.decimateMinMax(
            timestampsSec = ts,
            values = vals,
            startIdx = 0,
            endIdx = 4,
            tStart = 0.0,
            tEnd = 10.0,
            plotLeft = 0f,
            plotWidth = 100f,
            buckets = buckets,
            numBuckets = 10
        )

        // Bucket 1 lies between t=0 and t=2 with no sample -> must NOT flag hasNaN
        assertFalse(buckets[1].hasData)
        assertFalse(buckets[1].hasNaN)
        // Bucket 4 holds t=4.0 with NaN -> must flag hasNaN
        assertFalse(buckets[4].hasData)
        assertTrue(buckets[4].hasNaN)
    }

    @Test
    fun computeAutoBoundsAndNiceTicksHandleConstantAndSignedRanges() {
        val channels = Array(ChartSignal.COUNT) { FloatArray(10) { Float.NaN } }
        // Constant 0.0 signal for CAN_SPEED -> must produce non-zero span
        channels[ChartSignal.CAN_SPEED.ordinal].fill(0f)
        val flatBounds = SignalChartMath.computeAutoBounds(
            signals = listOf(ChartSignal.CAN_SPEED),
            channels = channels,
            startIdx = 0,
            endIdx = 9
        )
        assertTrue(flatBounds.maxVal > flatBounds.minVal)

        val ticks = SignalChartMath.computeNiceAxisTicks(-42f, 58f, targetTicks = 5)
        assertTrue(ticks.size in 3..8)
        assertTrue("Zero should appear as a clean tick for signed range", ticks.any { it == 0f })
    }

    @Test
    fun chartAutoBoundsStabilizerExpandsImmediatelyAndShrinksWithHysteresis() {
        val stabilizer = ChartAutoBoundsStabilizer()
        val initial = stabilizer.stabilize(0, "km/h", SignalChartMath.AxisBounds(0f, 40f))
        assertEquals(0f, initial.minVal, 1e-4f)
        assertEquals(40f, initial.maxVal, 1e-4f)

        // Small inward contraction (< 55% span triggers countdown, must NOT shrink immediately)
        repeat(10) {
            val held = stabilizer.stabilize(0, "km/h", SignalChartMath.AxisBounds(10f, 20f))
            assertEquals(0f, held.minVal, 1e-4f)
            assertEquals(40f, held.maxVal, 1e-4f)
        }

        // Sudden spike must expand on the very next frame
        val expanded = stabilizer.stabilize(0, "km/h", SignalChartMath.AxisBounds(0f, 80f))
        assertEquals(80f, expanded.maxVal, 1e-4f)

        // Sustained small range (< 55% span for >= 18 frames) shrinks cleanly
        var finalBounds = expanded
        repeat(20) {
            finalBounds = stabilizer.stabilize(0, "km/h", SignalChartMath.AxisBounds(5f, 15f))
        }
        assertEquals(5f, finalBounds.minVal, 1e-4f)
        assertEquals(15f, finalBounds.maxVal, 1e-4f)
    }

    @Test
    fun chartGlGeometryBuilderAndTripleBufferPackTracesAndLegendNonEmpty() {
        val buf = SignalChartRingBuffer(capacity = 600, channelCount = ChartSignal.COUNT)
        val row = FloatArray(ChartSignal.COUNT) { Float.NaN }
        for (i in 0 until 600) {
            row[ChartSignal.CAN_SPEED.ordinal] = 30f + (i % 20)
            row[ChartSignal.ACC_RANGE_Y.ordinal] = 45f - (i % 15) * 0.5f
            row[ChartSignal.CAN_AX.ordinal] = ((i % 10) - 5) * 0.25f
            buf.append(i * 0.05, row)
        }

        val builder = ChartGlGeometryBuilder(ringCapacity = 600, channelCount = ChartSignal.COUNT)
        val triple = ChartGlTripleBuffer()
        val atlas = BevGlyphAtlasMetrics.defaultForTests()
        val cfg = ChartGlConfig(
            widthPx = 1080,
            heightPx = 540,
            density = 2.625f,
            scaledDensity = 2.625f,
            selectedSignals = listOf(ChartSignal.CAN_SPEED, ChartSignal.ACC_RANGE_Y, ChartSignal.CAN_AX),
            layoutMode = ChartLayoutMode.GROUPED_BY_UNIT,
            yScaleMode = ChartYScaleMode.AUTO,
            timeWindowSec = 30f,
            cursorFrac = 0.5f
        )

        val workerBuf = triple.acquireWorkerBuffer()
        builder.buildFrame(workerBuf, buf, cfg, atlas, nowMs = 1000L)
        triple.publishWorkerBuffer()

        val (glBuf, swapped) = triple.acquireRenderBuffer()
        assertTrue(swapped)
        assertTrue(glBuf.solidVertexCount > 0)
        assertTrue(glBuf.lineVertexCount > 0)
        assertTrue(glBuf.traceVertexCount > 0)
        assertTrue(glBuf.textVertexCount > 0)
        assertEquals(3, glBuf.laneSliceCount)
        assertTrue(glBuf.laneSlices[0].scissorW > 0 && glBuf.laneSlices[0].scissorH > 0)

        // Second acquire before another publish reports not swapped
        val (_, swappedAgain) = triple.acquireRenderBuffer()
        assertFalse(swappedAgain)
    }

    @Test
    fun glyphAtlasSupportsChartUnicodeUnits() {
        val sqIdx = BevGlyphAtlasMetrics.indexForChar('\u00B2')
        val degIdx = BevGlyphAtlasMetrics.indexForChar('\u00B0')
        val dotIdx = BevGlyphAtlasMetrics.indexForChar('\u00B7')
        assertEquals(BevGlyphAtlasMetrics.SQUARED_INDEX, sqIdx)
        assertEquals(BevGlyphAtlasMetrics.DEGREE_INDEX, degIdx)
        assertEquals(BevGlyphAtlasMetrics.MIDDOT_INDEX, dotIdx)
        assertEquals('\u00B2', BevGlyphAtlasMetrics.charForIndex(sqIdx))
    }
}
