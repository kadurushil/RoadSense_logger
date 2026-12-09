package com.bajajauto.roadsense.fusion.engine

import com.bajajauto.roadsense.fusion.model.CalibrationParameters
import com.bajajauto.roadsense.vision.VisionDetection
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs

class SemanticDepthFusionTest {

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

    private fun syntheticCarBox(
        params: CalibrationParameters,
        intrinsics: CameraIntrinsics,
        yRadar: Float,
        xRadar: Float = 0.0f
    ): VisionDetection {
        val groundPt = SpatialProjectionEngine.project2DRadarToScreen(
            xRadar = xRadar,
            yRadar = yRadar,
            params = params,
            intrinsics = intrinsics,
            viewWidth = params.streamWidth,
            viewHeight = params.streamHeight,
            targetHeightM = -params.radarHeightM
        )!!
        val topPt = SpatialProjectionEngine.project2DRadarToScreen(
            xRadar = xRadar,
            yRadar = yRadar,
            params = params,
            intrinsics = intrinsics,
            viewWidth = params.streamWidth,
            viewHeight = params.streamHeight,
            targetHeightM = -params.radarHeightM + 1.50f
        )!!
        val halfW = (0.90f / yRadar) * (params.fx / params.streamWidth)
        val cx = (groundPt.normX + topPt.normX) * 0.5f
        return VisionDetection(
            classId = 2,
            label = "car",
            confidence = 0.85f,
            left = (cx - halfW).coerceIn(0f, 1f),
            top = topPt.normY.coerceIn(0f, 1f),
            right = (cx + halfW).coerceIn(0f, 1f),
            bottom = groundPt.normY.coerceIn(0f, 1f)
        )
    }

    @Test
    fun `semantic size prior recovers distance when phone tilts upward above horizon`() {
        val trueParams = CalibrationParameters(
            setbackM = 0f,
            lateralOffsetM = 0f,
            heightOffsetM = 0f,
            radarHeightM = 1.40f,
            pitchDeg = -2.0f, // Slightly tilted UPWARD toward sky!
            yawDeg = 0f,
            rollDeg = 6.0f
        )
        val intrinsics = testIntrinsics(trueParams)
        val det = syntheticCarBox(trueParams, intrinsics, yRadar = 12.0f, xRadar = 0.8f)

        val ipm = PrecomputedIpmTransform(
            trueParams, intrinsics,
            pitchDegOverride = -2.0f, rollDegOverride = 6.0f, yawDegOverride = 0f,
            heightMOverride = 1.40f, zeroOffsets = true
        )

        // Car bottom at 12m is above or barely near level horizon -> pure IPM fails/near-horizon,
        // while IVW fusion smoothly delivers semantic size-prior depth around 12m
        val fused = SemanticDepthEstimator.fuseIpmAndSemantic(det, ipm)
        assertNotNull("Expected semantic fallback when tilted upward", fused)
        assertEquals(12.0f, fused!!.yRadarM, 1.0f)
        assertEquals(0.8f, fused.xRadarM, 0.6f)
    }

    @Test
    fun `IVW reduces error vs pure IPM under hand pitch perturbation`() {
        val trueParams = CalibrationParameters(
            setbackM = 0f,
            lateralOffsetM = 0f,
            heightOffsetM = 0f,
            radarHeightM = 1.40f,
            pitchDeg = 6.0f,
            yawDeg = 0f,
            rollDeg = 0f
        )
        val intrinsics = testIntrinsics(trueParams)
        val trueDist = 20.0f
        val det = syntheticCarBox(trueParams, intrinsics, yRadar = trueDist)

        // Simulate 1.5° residual pitch lag while assuming larger pitchSigmaRad
        val perturbedIpm = PrecomputedIpmTransform(
            trueParams, intrinsics,
            pitchDegOverride = 7.5f,
            rollDegOverride = 0f,
            yawDegOverride = 0f,
            heightMOverride = 1.40f,
            zeroOffsets = true,
            pitchSigmaRad = Math.toRadians(1.5).toFloat(),
            heightSigmaM = 0.25f
        )
        val pureIpm = perturbedIpm.projectNormalizedBottomCenter(det)!!
        val fused = SemanticDepthEstimator.fuseIpmAndSemantic(det, perturbedIpm)!!

        val ipmErr = abs(pureIpm.yRadarM - trueDist)
        val fusedErr = abs(fused.yRadarM - trueDist)
        assertTrue("Expected fused error ($fusedErr) <= pure IPM error ($ipmErr)", fusedErr < ipmErr)
        assertTrue("Expected tighter fused sigmaY (${fused.sigmaYM}) than pure IPM (${pureIpm.sigmaYM})", fused.sigmaYM < pureIpm.sigmaYM)
    }

    @Test
    fun `falls back cleanly to pure IPM when top of close vehicle is clipped`() {
        val params = CalibrationParameters(
            setbackM = 0f,
            lateralOffsetM = 0f,
            heightOffsetM = 0f,
            radarHeightM = 1.40f,
            pitchDeg = 12.0f,
            yawDeg = 0f,
            rollDeg = 0f
        )
        val ipm = PrecomputedIpmTransform(
            params, testIntrinsics(params),
            pitchDegOverride = 12.0f, rollDegOverride = 0f, yawDegOverride = 0f,
            heightMOverride = 1.40f, zeroOffsets = true
        )
        val clippedTopCar = VisionDetection(2, "car", 0.90f, 0.30f, 0.01f, 0.70f, 0.85f)
        assertNull(SemanticDepthEstimator.estimateFromBoxHeight(clippedTopCar, ipm))

        val fused = SemanticDepthEstimator.fuseIpmAndSemantic(clippedTopCar, ipm)
        val pure = ipm.projectNormalizedBottomCenter(clippedTopCar)
        assertNotNull(fused)
        assertEquals(pure!!.yRadarM, fused!!.yRadarM, 1e-4f)
    }
}
