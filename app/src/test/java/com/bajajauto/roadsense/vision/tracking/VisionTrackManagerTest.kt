package com.bajajauto.roadsense.vision.tracking

import com.bajajauto.roadsense.fusion.engine.CameraIntrinsics
import com.bajajauto.roadsense.fusion.engine.PrecomputedIpmTransform
import com.bajajauto.roadsense.fusion.engine.SpatialProjectionEngine
import com.bajajauto.roadsense.fusion.model.CalibrationParameters
import com.bajajauto.roadsense.vision.VisionDetection
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class VisionTrackManagerTest {

    private val params = CalibrationParameters(
        setbackM = 0.30f,
        heightOffsetM = 0.50f,
        lateralOffsetM = 0.0f,
        radarHeightM = 0.95f,
        pitchDeg = 7.0f,
        yawDeg = 0.0f,
        rollDeg = 0.0f
    )
    private val intrinsics = CameraIntrinsics(
        fx = params.fx,
        fy = params.fy,
        cx = params.cx,
        cy = params.cy,
        imageWidth = params.streamWidth,
        imageHeight = params.streamHeight,
        hfovDeg = params.hfovDeg,
        vfovDeg = params.vfovDeg
    )
    private val ipm = PrecomputedIpmTransform(params, intrinsics)

    private fun detAtGround(
        xRadar: Float,
        yRadar: Float,
        classId: Int = 2,
        label: String = "car",
        conf: Float = 0.80f
    ): VisionDetection {
        val pt = SpatialProjectionEngine.project2DRadarToScreen(
            xRadar = xRadar,
            yRadar = yRadar,
            params = params,
            intrinsics = intrinsics,
            viewWidth = params.streamWidth,
            viewHeight = params.streamHeight,
            targetHeightM = -params.radarHeightM
        )!!
        val halfW = (0.9f / yRadar).coerceIn(0.02f, 0.16f)
        val boxH = (1.5f / yRadar).coerceIn(0.04f, 0.25f)
        return VisionDetection(
            classId = classId,
            label = label,
            confidence = conf,
            left = (pt.normX - halfW).coerceIn(0f, 1f),
            top = (pt.normY - boxH).coerceIn(0f, 1f),
            right = (pt.normX + halfW).coerceIn(0f, 1f),
            bottom = pt.normY.coerceIn(0f, 1f)
        )
    }

    @Test
    fun `promotes from TENTATIVE on hits 1-2 to CONFIRMED on hit 3 within 500ms`() {
        val manager = VisionTrackManager()
        val t0 = 1_000_000_000L

        val f1 = manager.update(listOf(detAtGround(0.2f, 18.0f)), ipm, t0)
        assertEquals(1, f1.size)
        assertEquals(VisionTrackStatus.TENTATIVE, f1[0].status)
        val tid = f1[0].trackId

        val f2 = manager.update(listOf(detAtGround(0.2f, 17.8f)), ipm, t0 + 100_000_000L)
        assertEquals(1, f2.size)
        assertEquals(tid, f2[0].trackId)
        assertEquals(VisionTrackStatus.TENTATIVE, f2[0].status)

        val f3 = manager.update(listOf(detAtGround(0.2f, 17.6f)), ipm, t0 + 200_000_000L)
        assertEquals(1, f3.size)
        assertEquals(tid, f3[0].trackId)
        assertEquals(VisionTrackStatus.CONFIRMED, f3[0].status)
    }

    @Test
    fun `kalman filter converges on constant velocity approaching vehicle`() {
        val manager = VisionTrackManager()
        val t0 = 10_000_000_000L
        val dtNs = 100_000_000L // 10 Hz
        var tracks: List<VisionTrackedObject> = emptyList()

        // Approach from 26m down to 16m over 1.0s (vy = -10.0 m/s)
        for (i in 0..10) {
            val y = 26.0f - i * 1.0f
            tracks = manager.update(listOf(detAtGround(0.0f, y)), ipm, t0 + i * dtNs)
        }

        assertEquals(1, tracks.size)
        val trk = tracks[0]
        assertEquals(VisionTrackStatus.CONFIRMED, trk.status)
        assertEquals(16.0f, trk.yM, 1.0f)
        assertTrue("Expected vy near -10 m/s, got ${trk.vyMps}", trk.vyMps in -11.5f..-8.5f)
        assertTrue("Expected finite TTC < 3.0s, got ${trk.ttcSec}", trk.ttcSec.isFinite() && trk.ttcSec < 3.0f)
    }

    @Test
    fun `confirmed track coasts up to 400ms then prunes cleanly`() {
        val manager = VisionTrackManager()
        val t0 = 5_000_000_000L
        val dtNs = 100_000_000L

        // Confirm track over 4 frames
        var tracks = emptyList<VisionTrackedObject>()
        for (i in 0..3) {
            tracks = manager.update(listOf(detAtGround(0f, 20f - i * 0.5f)), ipm, t0 + i * dtNs)
        }
        val confirmedId = tracks[0].trackId
        assertEquals(VisionTrackStatus.CONFIRMED, tracks[0].status)

        // Missing at +200ms after last hit -> COASTING
        val coasted = manager.update(emptyList(), ipm, t0 + 5 * dtNs)
        assertEquals(1, coasted.size)
        assertEquals(confirmedId, coasted[0].trackId)
        assertEquals(VisionTrackStatus.COASTING, coasted[0].status)

        // Missing at +500ms (> 400ms) -> deleted
        val deleted = manager.update(emptyList(), ipm, t0 + 8 * dtNs)
        assertTrue(deleted.isEmpty())
    }

    @Test
    fun `class family gate prevents person detection stealing confirmed car track and reset clears IDs`() {
        val manager = VisionTrackManager()
        val t0 = 2_000_000_000L
        val dtNs = 100_000_000L

        for (i in 0..2) {
            manager.update(listOf(detAtGround(0f, 15f, classId = 2, label = "car")), ipm, t0 + i * dtNs)
        }

        // Feed only a person at the same position -> car track coasts, person gets new tentative ID
        val mixed = manager.update(
            listOf(detAtGround(0f, 15f, classId = 0, label = "person")),
            ipm,
            t0 + 3 * dtNs
        )
        assertEquals(2, mixed.size)
        assertEquals(1, mixed.count { it.label == "car" && it.status == VisionTrackStatus.COASTING })
        assertEquals(1, mixed.count { it.label == "person" && it.status == VisionTrackStatus.TENTATIVE })

        manager.reset()
        val afterReset = manager.update(listOf(detAtGround(0f, 15f)), ipm, t0 + 4 * dtNs)
        assertEquals(1, afterReset.size)
        assertEquals(1, afterReset[0].trackId)
    }
}
