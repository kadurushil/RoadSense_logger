package com.bajajauto.roadsense.fusion.engine

import com.bajajauto.roadsense.fusion.model.CalibrationParameters
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs

class VisionIpmProjectorTest {

    private fun testIntrinsics(params: CalibrationParameters): CameraIntrinsics = CameraIntrinsics(
        fx = params.fx,
        fy = params.fy,
        cx = params.cx,
        cy = params.cy,
        imageWidth = params.streamWidth,
        imageHeight = params.streamHeight,
        hfovDeg = params.hfovDeg,
        vfovDeg = params.vfovDeg
    )

    @Test
    fun `exact round trip with SpatialProjectionEngine across ground grid`() {
        val params = CalibrationParameters(
            setbackM = 0.30f,
            heightOffsetM = 0.50f,
            lateralOffsetM = 0.05f,
            radarHeightM = 0.95f,
            pitchDeg = 7.0f,
            yawDeg = -1.5f,
            rollDeg = 2.0f
        )
        val intrinsics = testIntrinsics(params)
        val ipm = PrecomputedIpmTransform(params, intrinsics)
        val roadZ = -params.radarHeightM

        val lateralSamples = listOf(-4.5f, -1.8f, 0.0f, 2.2f, 5.0f)
        val rangeSamples = listOf(5.0f, 10.0f, 18.0f, 30.0f, 48.0f)

        for (yRadar in rangeSamples) {
            for (xRadar in lateralSamples) {
                val projected = SpatialProjectionEngine.project2DRadarToScreen(
                    xRadar = xRadar,
                    yRadar = yRadar,
                    params = params,
                    intrinsics = intrinsics,
                    viewWidth = params.streamWidth,
                    viewHeight = params.streamHeight,
                    targetHeightM = roadZ
                )
                assertNotNull("Expected valid screen projection for ($xRadar, $yRadar)", projected)
                val recovered = ipm.projectNormalizedBottomCenter(projected!!.normX, projected.normY)
                assertNotNull("Expected valid IPM recovery for ($xRadar, $yRadar)", recovered)

                assertEquals("X mismatch at ($xRadar, $yRadar)", xRadar, recovered!!.xRadarM, 0.02f)
                assertEquals("Y mismatch at ($xRadar, $yRadar)", yRadar, recovered.yRadarM, 0.02f)
            }
        }
    }

    @Test
    fun `parity with ground_plane_projector py reference geometry`() {
        val params = CalibrationParameters(
            setbackM = 0.0f,
            heightOffsetM = 0.50f,
            lateralOffsetM = 0.0f,
            radarHeightM = 0.95f, // H_cam = 1.45 m
            pitchDeg = 7.0f,
            yawDeg = 0.0f,
            rollDeg = 0.0f,
            streamWidth = 1920,
            streamHeight = 1080,
            fx = 1486.473f,
            fy = 1486.473f,
            cx = 960.0f,
            cy = 540.0f
        )
        val ipm = PrecomputedIpmTransform(params, intrinsics = null)
        val res = ipm.projectPixelBottomCenter(uPx = 960.0f, vPx = 800.0f, viewW = 1920, viewH = 1080)

        assertNotNull(res)
        // Expected analytical ground_plane_projector.py value: x_fwd ~= 4.766 m, y_left ~= 0.0 m
        assertEquals(0.0f, res!!.xRadarM, 0.01f)
        assertEquals(4.766f, res.yRadarM, 0.05f)
        assertFalse(res.isBottomClipped)
    }

    @Test
    fun `rejects rays above horizon or outside 1_5m to 75m envelope`() {
        val params = CalibrationParameters(pitchDeg = 7.0f, yawDeg = 0.0f, rollDeg = 0.0f)
        val ipm = PrecomputedIpmTransform(params, testIntrinsics(params))

        // Sky / above horizon (horizon at ~0.331 for +7° pitch)
        assertNull(ipm.projectNormalizedBottomCenter(0.5f, 0.15f))
        // Just below horizon (> 75m shallow grazing ray at vNorm=0.34)
        assertNull(ipm.projectNormalizedBottomCenter(0.5f, 0.34f))
        // Immediately on front bumper (< 1.5m)
        val tooClose = PrecomputedIpmTransform(
            params.copy(radarHeightM = 0.40f, heightOffsetM = 0.20f, setbackM = 0.0f, pitchDeg = 35.0f),
            null
        )
        assertNull(tooClose.projectNormalizedBottomCenter(0.5f, 0.99f))
    }

    @Test
    fun `quadratic sigmaY scaling and bottom edge clipping inflation`() {
        val params = CalibrationParameters(pitchDeg = 7.0f, yawDeg = 0.0f, rollDeg = 0.0f)
        val intrinsics = testIntrinsics(params)
        val ipm = PrecomputedIpmTransform(params, intrinsics)
        val roadZ = -params.radarHeightM

        val p10 = SpatialProjectionEngine.project2DRadarToScreen(0f, 10f, params, intrinsics, 1920, 1080, roadZ)!!
        val p30 = SpatialProjectionEngine.project2DRadarToScreen(0f, 30f, params, intrinsics, 1920, 1080, roadZ)!!

        val g10 = ipm.projectNormalizedBottomCenter(p10.normX, p10.normY)!!
        val g30 = ipm.projectNormalizedBottomCenter(p30.normX, p30.normY)!!

        val ratio = g30.sigmaYM / g10.sigmaYM
        // Both are above the 0.35m floor, or check exact ratio behavior (>= 4x for 3x range)
        assertTrue("Expected longitudinal uncertainty to grow rapidly with distance (ratio=$ratio)", ratio >= 4.0f)
        assertTrue("Expected sigmaY > sigmaX at 30m", g30.sigmaYM > g30.sigmaXM)

        val normalNear = ipm.projectNormalizedBottomCenter(0.5f, 0.96f)!!
        val clippedNear = ipm.projectNormalizedBottomCenter(0.5f, 0.99f)!!
        assertFalse(normalNear.isBottomClipped)
        assertTrue(clippedNear.isBottomClipped)
        assertTrue(abs(clippedNear.sigmaYM) > abs(normalNear.sigmaYM))
    }
}
