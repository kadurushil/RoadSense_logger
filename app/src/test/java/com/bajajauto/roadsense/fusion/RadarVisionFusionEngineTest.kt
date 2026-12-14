package com.bajajauto.roadsense.fusion

import com.bajajauto.roadsense.fusion.engine.CameraIntrinsics
import com.bajajauto.roadsense.fusion.engine.RadarVisionFusionEngine
import com.bajajauto.roadsense.fusion.engine.SpatialProjectionEngine
import com.bajajauto.roadsense.fusion.model.CalibrationParameters
import com.bajajauto.roadsense.fusion.model.FusionTrackStatus
import com.bajajauto.roadsense.models.RadarFrame
import com.bajajauto.roadsense.models.RadarHeader
import com.bajajauto.roadsense.models.RadarTrack
import com.bajajauto.roadsense.models.RawRadarPacket
import com.bajajauto.roadsense.vision.VisionDelegateMode
import com.bajajauto.roadsense.vision.VisionExtrinsicsMode
import com.bajajauto.roadsense.vision.VisionFrameResult
import com.bajajauto.roadsense.vision.VisionModelSpec
import com.bajajauto.roadsense.vision.VisionThermalMode
import com.bajajauto.roadsense.vision.tracking.VisionTrackStatus
import com.bajajauto.roadsense.vision.tracking.VisionTrackedObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.hypot

class RadarVisionFusionEngineTest {

    private val defaultParams = CalibrationParameters(
        setbackM = 0.30f,
        heightOffsetM = 0.50f,
        lateralOffsetM = 0.0f,
        radarHeightM = 0.95f,
        pitchDeg = 7.0f,
        yawDeg = 0.0f,
        rollDeg = 0.0f,
        streamWidth = 1920,
        streamHeight = 1080,
        fx = 1486.5f,
        fy = 1486.5f,
        cx = 960.0f,
        cy = 540.0f,
        hfovDeg = 65.7f
    )

    private val defaultIntrinsics = CameraIntrinsics(
        fx = 1486.5f,
        fy = 1486.5f,
        cx = 960.0f,
        cy = 540.0f,
        imageWidth = 1920,
        imageHeight = 1080,
        videoWidth = 1920f,
        videoHeight = 1080f,
        videoOffsetX = 0f,
        videoOffsetY = 0f,
        hfovDeg = 65.7f,
        vfovDeg = 39.8f
    )

    private fun makeRadarFrame(
        frameNum: Long,
        hostMonoNs: Long,
        tracks: List<RadarTrack>
    ): RadarFrame {
        val header = RadarHeader(
            version = 1L,
            totalPacketLen = 40,
            platform = 0xA1843L,
            frameNumber = frameNum,
            timeCpuCycles = frameNum * 1000L,
            numDetectedObj = 0,
            numTLVs = 1,
            subFrameNumber = 0
        )
        val raw = RawRadarPacket(
            header = header,
            payload = ByteArray(0),
            hostTimestampNs = hostMonoNs,
            wallClockTimestampMs = hostMonoNs / 1_000_000L
        )
        return RadarFrame(header = header, tracks = tracks, rawPacket = raw)
    }

    private fun makeVisionBoxForTarget(
        trackId: Int,
        label: String,
        xM: Float,
        yM: Float,
        vxMps: Float = 0f,
        vyMps: Float = 0f,
        status: VisionTrackStatus = VisionTrackStatus.CONFIRMED,
        sigmaX: Float = 0.6f,
        sigmaY: Float = 1.5f
    ): VisionTrackedObject {
        val basePt = SpatialProjectionEngine.project2DRadarToScreen(
            xRadar = xM,
            yRadar = yM,
            params = defaultParams,
            intrinsics = defaultIntrinsics,
            viewWidth = 1920,
            viewHeight = 1080,
            targetHeightM = -defaultParams.radarHeightM
        )!!
        val topPt = SpatialProjectionEngine.project2DRadarToScreen(
            xRadar = xM,
            yRadar = yM,
            params = defaultParams,
            intrinsics = defaultIntrinsics,
            viewWidth = 1920,
            viewHeight = 1080,
            targetHeightM = -defaultParams.radarHeightM + 1.5f
        )!!
        val halfW = (0.06f * (14f / yM.coerceAtLeast(4f))).coerceIn(0.03f, 0.16f)
        val left = (basePt.normX - halfW).coerceIn(0f, 1f)
        val right = (basePt.normX + halfW).coerceIn(0f, 1f)
        val top = topPt.normY.coerceIn(0f, 0.95f)
        val bottom = basePt.normY.coerceIn(top + 0.04f, 1f)
        return VisionTrackedObject(
            trackId = trackId,
            classId = 2,
            label = label,
            confidence = 0.88f,
            status = status,
            left = left,
            top = top,
            right = right,
            bottom = bottom,
            hasGroundProjection = true,
            xM = xM,
            yM = yM,
            vxMps = vxMps,
            vyMps = vyMps,
            speedMps = hypot(vxMps, vyMps),
            headingRad = null,
            rangeM = hypot(xM, yM),
            sigmaXM = sigmaX,
            sigmaYM = sigmaY,
            ttcSec = if (vyMps < -0.3f) yM / -vyMps else Float.POSITIVE_INFINITY,
            isBottomClipped = false,
            ageFrames = 5,
            missedFrames = 0
        )
    }

    private fun makeVisionResult(
        hostMonoNs: Long,
        tracks: List<VisionTrackedObject>,
        extrinsicsMode: VisionExtrinsicsMode = VisionExtrinsicsMode.MOUNTED_CALIBRATED
    ): VisionFrameResult = VisionFrameResult(
        frameTimestampNs = hostMonoNs,
        hostCaptureMonoNs = hostMonoNs,
        detections = emptyList(),
        preprocessMs = 1f,
        inferMs = 30f,
        postprocessMs = 1f,
        totalMs = 32f,
        effectiveFps = 10f,
        modelSpec = VisionModelSpec.YOLOV8N_FP16,
        requestedDelegate = VisionDelegateMode.GPU_DELEGATE_V2,
        activeDelegateLabel = "GPU v2",
        thermalMode = VisionThermalMode.NOMINAL_10HZ,
        batteryTempC = 35f,
        droppedBusyFrames = 0L,
        tracks = tracks,
        extrinsicsMode = extrinsicsMode
    )

    @Test
    fun dualDomainAssociationPromotesOnFrame2AndLatchesThroughBriefVisionBlink() {
        val engine = RadarVisionFusionEngine()
        val radarTrack = RadarTrack(
            tid = 12, x = 0.5f, y = 14.0f, vx = 0.0f, vy = -2.0f,
            xSize = 2.0f, ySize = 0.9f, state = 3
        )
        val visTrack = makeVisionBoxForTarget(trackId = 7, label = "car", xM = 0.7f, yM = 14.8f, vyMps = -1.8f)

        val t0 = 1_000_000_000L
        // Frame 1: matchStreak = 1 -> stays RADAR_ONLY_PASSIVE until corroborated on frame 2
        val snap1 = engine.fuse(
            radarFrame = makeRadarFrame(1, t0, listOf(radarTrack)),
            visionResult = makeVisionResult(t0 - 20_000_000L, listOf(visTrack)),
            calibrationParams = defaultParams,
            intrinsics = defaultIntrinsics,
            isVisionLiveActive = true
        )
        assertTrue(snap1.isVisionLinked)
        assertEquals(FusionTrackStatus.RADAR_ONLY_PASSIVE, snap1.radarStatusByTid[12]?.status)
        assertEquals(0, snap1.confirmedFusedCount)

        // Frame 2: matchStreak = 2 -> promotes to CONFIRMED_FUSED with Radar kinematics + Vision class
        val t1 = t0 + 50_000_000L
        val snap2 = engine.fuse(
            radarFrame = makeRadarFrame(2, t1, listOf(radarTrack)),
            visionResult = makeVisionResult(t1 - 15_000_000L, listOf(visTrack)),
            calibrationParams = defaultParams,
            intrinsics = defaultIntrinsics,
            isVisionLiveActive = true
        )
        val fused = snap2.radarStatusByTid[12]
        assertNotNull(fused)
        assertEquals(FusionTrackStatus.CONFIRMED_FUSED, fused!!.status)
        assertEquals("car", fused.semanticLabel)
        assertEquals("CAR", fused.shortClassTag)
        assertEquals(7, fused.visionTrackId)
        assertEquals(14.0f, fused.yM, 1e-4f)
        assertEquals(-2.0f, fused.vyMps, 1e-4f)
        assertEquals(1, snap2.confirmedFusedCount)

        // Frames 3..5: Brief 3-frame YOLO dropout keeps CONFIRMED_FUSED latched
        for (miss in 1..3) {
            val tm = t1 + miss * 50_000_000L
            val snapMiss = engine.fuse(
                radarFrame = makeRadarFrame(2L + miss, tm, listOf(radarTrack)),
                visionResult = makeVisionResult(tm - 10_000_000L, emptyList()),
                calibrationParams = defaultParams,
                intrinsics = defaultIntrinsics,
                isVisionLiveActive = true
            )
            assertEquals("Grace miss #$miss should stay CONFIRMED_FUSED", FusionTrackStatus.CONFIRMED_FUSED, snapMiss.radarStatusByTid[12]?.status)
        }

        // Frame 6 (4th consecutive miss): releases latch back to RADAR_ONLY_PASSIVE
        val tRelease = t1 + 4 * 50_000_000L
        val snapRelease = engine.fuse(
            radarFrame = makeRadarFrame(6, tRelease, listOf(radarTrack)),
            visionResult = makeVisionResult(tRelease - 10_000_000L, emptyList()),
            calibrationParams = defaultParams,
            intrinsics = defaultIntrinsics,
            isVisionLiveActive = true
        )
        assertEquals(FusionTrackStatus.RADAR_ONLY_PASSIVE, snapRelease.radarStatusByTid[12]?.status)
    }

    @Test
    fun unmatchedInFovClutterSuppressesAtFrame8WhileOutOfFovAndLongRangeStayPassive() {
        val engine = RadarVisionFusionEngine()
        val inFovClutter = RadarTrack(tid = 1, x = 0.0f, y = 12.0f, vx = 0f, vy = 0f, xSize = 1.0f, ySize = 1.0f, state = 3, isStationary = true)
        val outOfFovTrack = RadarTrack(tid = 2, x = 25.0f, y = 10.0f, vx = 0f, vy = 0f, xSize = 1.0f, ySize = 1.0f, state = 3)
        val longRangeTrack = RadarTrack(tid = 3, x = 0.0f, y = 45.0f, vx = 0f, vy = -1f, xSize = 1.5f, ySize = 1.5f, state = 3)

        val tracks = listOf(inFovClutter, outOfFovTrack, longRangeTrack)
        val tBase = 5_000_000_000L

        for (step in 1..7) {
            val ts = tBase + step * 50_000_000L
            val snap = engine.fuse(
                radarFrame = makeRadarFrame(step.toLong(), ts, tracks),
                visionResult = makeVisionResult(ts - 10_000_000L, emptyList()),
                calibrationParams = defaultParams,
                intrinsics = defaultIntrinsics,
                isVisionLiveActive = true
            )
            assertEquals("Frame $step should still be passive", FusionTrackStatus.RADAR_ONLY_PASSIVE, snap.radarStatusByTid[1]?.status)
            assertEquals(FusionTrackStatus.RADAR_ONLY_PASSIVE, snap.radarStatusByTid[2]?.status)
            assertEquals(FusionTrackStatus.RADAR_ONLY_PASSIVE, snap.radarStatusByTid[3]?.status)
        }

        // Frame 8 (~400 ms): in-FOV unmatched track transitions to RADAR_CLUTTER_SUPPRESSED
        val ts8 = tBase + 8 * 50_000_000L
        val snap8 = engine.fuse(
            radarFrame = makeRadarFrame(8L, ts8, tracks),
            visionResult = makeVisionResult(ts8 - 10_000_000L, emptyList()),
            calibrationParams = defaultParams,
            intrinsics = defaultIntrinsics,
            isVisionLiveActive = true
        )
        assertEquals(FusionTrackStatus.RADAR_CLUTTER_SUPPRESSED, snap8.radarStatusByTid[1]?.status)
        assertEquals(1, snap8.clutterSuppressedCount)
        assertEquals(FusionTrackStatus.RADAR_ONLY_PASSIVE, snap8.radarStatusByTid[2]?.status)
        assertEquals(FusionTrackStatus.RADAR_ONLY_PASSIVE, snap8.radarStatusByTid[3]?.status)
    }

    @Test
    fun temporalExtrapolationAndStaleVisionCutoffWorkAccurately() {
        val engine = RadarVisionFusionEngine()
        // Moving target closing at vy = -5 m/s: at t_v it was at 15.0m; 100ms later at t_r it is at 14.5m
        val radarTrack = RadarTrack(tid = 20, x = 0.0f, y = 14.5f, vx = 0f, vy = -5.0f, xSize = 2f, ySize = 1f, state = 3)
        val visTrack = makeVisionBoxForTarget(trackId = 3, label = "car", xM = 0.0f, yM = 15.0f, vyMps = -5.0f)

        val t0 = 2_000_000_000L
        // Two frames with 100 ms vision lag -> extrapolates cleanly & fuses
        engine.fuse(makeRadarFrame(1, t0, listOf(radarTrack)), makeVisionResult(t0 - 100_000_000L, listOf(visTrack)), defaultParams, defaultIntrinsics, true)
        val snap2 = engine.fuse(makeRadarFrame(2, t0 + 50_000_000L, listOf(radarTrack)), makeVisionResult(t0 - 50_000_000L, listOf(visTrack)), defaultParams, defaultIntrinsics, true)
        assertTrue(snap2.isVisionLinked)
        assertEquals(FusionTrackStatus.CONFIRMED_FUSED, snap2.radarStatusByTid[20]?.status)

        // Vision older than 350 ms -> unlinked passive fallback
        val snapStale = engine.fuse(
            radarFrame = makeRadarFrame(3, t0 + 500_000_000L, listOf(radarTrack)),
            visionResult = makeVisionResult(t0 + 50_000_000L, listOf(visTrack)),
            calibrationParams = defaultParams,
            intrinsics = defaultIntrinsics,
            isVisionLiveActive = true
        )
        assertFalse(snapStale.isVisionLinked)
        assertEquals(FusionTrackStatus.RADAR_ONLY_PASSIVE, snapStale.radarStatusByTid[20]?.status)
    }

    @Test
    fun adjacentVehiclesAssociateOneToOneAndHandheldModeFusesWithoutClutterSuppression() {
        val engine = RadarVisionFusionEngine()
        val leftCar = RadarTrack(tid = 101, x = -2.0f, y = 16.0f, vx = 0f, vy = -1f, xSize = 2f, ySize = 1f, state = 3)
        val rightCar = RadarTrack(tid = 102, x = 2.0f, y = 16.0f, vx = 0f, vy = -1f, xSize = 2f, ySize = 1f, state = 3)
        val visLeft = makeVisionBoxForTarget(trackId = 10, label = "car", xM = -1.9f, yM = 16.2f)
        val visRight = makeVisionBoxForTarget(trackId = 11, label = "truck", xM = 2.1f, yM = 15.8f)

        val t0 = 3_000_000_000L
        engine.fuse(makeRadarFrame(1, t0, listOf(leftCar, rightCar)), makeVisionResult(t0, listOf(visLeft, visRight)), defaultParams, defaultIntrinsics, true)
        val snap2 = engine.fuse(makeRadarFrame(2, t0 + 50_000_000L, listOf(leftCar, rightCar)), makeVisionResult(t0 + 50_000_000L, listOf(visLeft, visRight)), defaultParams, defaultIntrinsics, true)

        assertEquals(2, snap2.confirmedFusedCount)
        assertEquals(10, snap2.radarStatusByTid[101]?.visionTrackId)
        assertEquals("car", snap2.radarStatusByTid[101]?.semanticLabel)
        assertEquals(11, snap2.radarStatusByTid[102]?.visionTrackId)
        assertEquals("truck", snap2.radarStatusByTid[102]?.semanticLabel)

        // Handheld mode: ground-domain fusion still works (even with shifted screen bbox),
        // while unmatched in-FOV radar tracks stay RADAR_ONLY_PASSIVE (clutter suppression disabled).
        val hhEngine = RadarVisionFusionEngine()
        val unmatchedInFov = RadarTrack(tid = 205, x = 0.0f, y = 12.0f, vx = 0f, vy = 0f, xSize = 1f, ySize = 1f, state = 3, isStationary = true)
        val shiftedBox = visLeft.copy(left = 0.01f, top = 0.01f, right = 0.05f, bottom = 0.05f, xM = -1.9f, yM = 16.2f)
        var lastSnap = hhEngine.fuse(
            radarFrame = makeRadarFrame(1, t0, listOf(leftCar, unmatchedInFov)),
            visionResult = makeVisionResult(t0, listOf(shiftedBox), VisionExtrinsicsMode.HANDHELD_DYNAMIC),
            calibrationParams = defaultParams,
            intrinsics = defaultIntrinsics,
            isVisionLiveActive = true,
            extrinsicsMode = VisionExtrinsicsMode.HANDHELD_DYNAMIC
        )
        for (i in 2..10) {
            val ts = t0 + i * 50_000_000L
            lastSnap = hhEngine.fuse(
                radarFrame = makeRadarFrame(i.toLong(), ts, listOf(leftCar, unmatchedInFov)),
                visionResult = makeVisionResult(ts, listOf(shiftedBox), VisionExtrinsicsMode.HANDHELD_DYNAMIC),
                calibrationParams = defaultParams,
                intrinsics = defaultIntrinsics,
                isVisionLiveActive = true,
                extrinsicsMode = VisionExtrinsicsMode.HANDHELD_DYNAMIC
            )
        }
        assertTrue(lastSnap.isVisionLinked)
        assertEquals(FusionTrackStatus.CONFIRMED_FUSED, lastSnap.radarStatusByTid[101]?.status)
        assertEquals(FusionTrackStatus.RADAR_ONLY_PASSIVE, lastSnap.radarStatusByTid[205]?.status)
        assertEquals(0, lastSnap.clutterSuppressedCount)
    }

    @Test
    fun groundMatchFusesDirectlyEvenWhenReprojectionMissesBoundingBox() {
        val engine = RadarVisionFusionEngine()
        val radarTrack = RadarTrack(tid = 30, x = 0.3f, y = 10.0f, vx = 0f, vy = -1.0f, xSize = 1.2f, ySize = 0.8f, state = 3)
        // Simulate partial desk/bumper occlusion where ground (xM, yM) matches but screen bbox is shifted up
        val occludedPerson = makeVisionBoxForTarget(trackId = 15, label = "person", xM = 0.4f, yM = 10.4f)
            .copy(top = 0.10f, bottom = 0.30f)

        val t0 = 4_000_000_000L
        engine.fuse(makeRadarFrame(1, t0, listOf(radarTrack)), makeVisionResult(t0, listOf(occludedPerson)), defaultParams, defaultIntrinsics, true)
        val snap2 = engine.fuse(makeRadarFrame(2, t0 + 50_000_000L, listOf(radarTrack)), makeVisionResult(t0 + 50_000_000L, listOf(occludedPerson)), defaultParams, defaultIntrinsics, true)

        assertEquals(FusionTrackStatus.CONFIRMED_FUSED, snap2.radarStatusByTid[30]?.status)
        assertEquals("person", snap2.radarStatusByTid[30]?.semanticLabel)
    }
}
