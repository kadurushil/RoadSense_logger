package com.bajajauto.roadsense.fusion

import com.bajajauto.roadsense.fusion.engine.FusionFcwEvaluator
import com.bajajauto.roadsense.fusion.model.FusedFcwLevel
import com.bajajauto.roadsense.fusion.model.FusedTrack
import com.bajajauto.roadsense.fusion.model.FusionTrackStatus
import com.bajajauto.roadsense.models.RadarAccTarget
import com.bajajauto.roadsense.models.RadarBsdAlert
import com.bajajauto.roadsense.models.RadarCanOutputs
import com.bajajauto.roadsense.models.RadarFcwAlert
import com.bajajauto.roadsense.models.RadarFrame
import com.bajajauto.roadsense.models.RadarHeader
import com.bajajauto.roadsense.models.RawRadarPacket
import org.junit.Assert.assertEquals
import org.junit.Test

class FusionFcwEvaluatorTest {

    private fun makeFrameWithFcw(fcw: RadarFcwAlert?): RadarFrame {
        val header = RadarHeader(1L, 40, 0xA1843L, 10L, 1000L, 0, 1, 0)
        val raw = RawRadarPacket(header, ByteArray(0), 1_000_000_000L, 1000L)
        return RadarFrame(
            header = header,
            canOutputs = fcw?.let {
                RadarCanOutputs(
                    fcw = it,
                    bsd = RadarBsdAlert(false, false, 0, 25.5f),
                    acc = RadarAccTarget(0, 0f, 0f, 0f, 0f, 0f)
                )
            },
            rawPacket = raw
        )
    }

    @Test
    fun confirmedFusedClosingTargetEmitsCriticalFused() {
        val fusedCar = FusedTrack(
            status = FusionTrackStatus.CONFIRMED_FUSED,
            radarTrackId = 5,
            visionTrackId = 2,
            semanticLabel = "car",
            xM = 0.2f,
            yM = 11.2f,
            vxMps = 0f,
            vyMps = -8.0f,
            rangeM = 11.2f,
            ttcSec = 1.4f
        )
        val decision = FusionFcwEvaluator.evaluate(
            fusedTracks = listOf(fusedCar),
            radarFrame = makeFrameWithFcw(null),
            isVisionLinked = true
        )
        assertEquals(FusedFcwLevel.CRITICAL_FUSED, decision.level)
        assertEquals(5, decision.targetTrackId)
        assertEquals("CAR", decision.targetLabel)
    }

    @Test
    fun hardwareFcwOnSuppressedClutterIsSuppressedWhenNotRapidClosingFailSafe() {
        val clutter = FusedTrack(
            status = FusionTrackStatus.RADAR_CLUTTER_SUPPRESSED,
            radarTrackId = 8,
            visionTrackId = null,
            semanticLabel = null,
            xM = 0.1f,
            yM = 12.0f,
            vxMps = 0f,
            vyMps = -1.2f,
            rangeM = 12.0f,
            ttcSec = 10.0f,
            isStationary = true,
            unmatchedInFovStreak = 12
        )
        val hwFcw = RadarFcwAlert(stage = 1, trackId = 8, ttcSec = 2.4f, targetY = 12.0f, targetX = 0.1f, targetVy = -1.2f, targetVx = 0f)
        val decision = FusionFcwEvaluator.evaluate(
            fusedTracks = listOf(clutter),
            radarFrame = makeFrameWithFcw(hwFcw),
            isVisionLinked = true
        )
        assertEquals(FusedFcwLevel.SUPPRESSED_CLUTTER_ALERT, decision.level)
        assertEquals(8, decision.targetTrackId)
    }

    @Test
    fun rapidClosingStage2TargetIsNeverSuppressedByClutterGate() {
        val rapidObstacle = FusedTrack(
            status = FusionTrackStatus.RADAR_CLUTTER_SUPPRESSED,
            radarTrackId = 9,
            visionTrackId = null,
            semanticLabel = null,
            xM = 0.0f,
            yM = 5.5f,
            vxMps = 0f,
            vyMps = -5.0f,
            rangeM = 5.5f,
            ttcSec = 1.1f,
            unmatchedInFovStreak = 10
        )
        val hwFcw = RadarFcwAlert(stage = 2, trackId = 9, ttcSec = 1.1f, targetY = 5.5f, targetX = 0f, targetVy = -5.0f, targetVx = 0f)
        val decision = FusionFcwEvaluator.evaluate(
            fusedTracks = listOf(rapidObstacle),
            radarFrame = makeFrameWithFcw(hwFcw),
            isVisionLinked = true
        )
        assertEquals(FusedFcwLevel.RADAR_ONLY_FALLBACK, decision.level)
        assertEquals(9, decision.targetTrackId)
    }

    @Test
    fun passiveLongRangeRadarTrackPreservesBaselineRadarFcwFallback() {
        val farTrack = FusedTrack(
            status = FusionTrackStatus.RADAR_ONLY_PASSIVE,
            radarTrackId = 14,
            visionTrackId = null,
            semanticLabel = null,
            xM = 0.3f,
            yM = 42.0f,
            vxMps = 0f,
            vyMps = -10.0f,
            rangeM = 42.0f,
            ttcSec = 4.2f
        )
        val hwFcw = RadarFcwAlert(stage = 1, trackId = 14, ttcSec = 2.6f, targetY = 42.0f, targetX = 0.3f, targetVy = -10.0f, targetVx = 0f)
        val decision = FusionFcwEvaluator.evaluate(
            fusedTracks = listOf(farTrack),
            radarFrame = makeFrameWithFcw(hwFcw),
            isVisionLinked = true
        )
        assertEquals(FusedFcwLevel.RADAR_ONLY_FALLBACK, decision.level)
        assertEquals(14, decision.targetTrackId)
    }

    @Test
    fun visionOnlyClosingInCorridorEmitsSoftVisionPreAlert() {
        val visCar = FusedTrack(
            status = FusionTrackStatus.VISION_ONLY,
            radarTrackId = null,
            visionTrackId = 4,
            semanticLabel = "car",
            xM = 0.1f,
            yM = 12.0f,
            vxMps = 0f,
            vyMps = -6.0f,
            rangeM = 12.0f,
            ttcSec = 2.0f
        )
        val decision = FusionFcwEvaluator.evaluate(
            fusedTracks = listOf(visCar),
            radarFrame = makeFrameWithFcw(null),
            isVisionLinked = true
        )
        assertEquals(FusedFcwLevel.VISION_PRE_ALERT, decision.level)
        assertEquals(4, decision.targetTrackId)
        assertEquals("CAR", decision.targetLabel)
    }
}
