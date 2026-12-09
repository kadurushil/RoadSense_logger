package com.bajajauto.roadsense.fusion.engine

import com.bajajauto.roadsense.fusion.model.CalibrationParameters
import com.bajajauto.roadsense.vision.VisionDetection
import org.junit.Assert.assertEquals
import org.junit.Test

class OnlineCameraHeightEstimatorTest {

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

    private fun syntheticObjectBox(
        params: CalibrationParameters,
        intrinsics: CameraIntrinsics,
        xRadar: Float,
        yRadar: Float,
        objHeightM: Float,
        objWidthM: Float,
        label: String,
        conf: Float = 0.85f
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
            targetHeightM = -params.radarHeightM + objHeightM
        )!!
        val halfW = (objWidthM * 0.5f) / yRadar * (params.fx / params.streamWidth)
        val cx = (groundPt.normX + topPt.normX) * 0.5f
        return VisionDetection(
            classId = 0,
            label = label,
            confidence = conf,
            left = (cx - halfW).coerceIn(0f, 1f),
            top = topPt.normY.coerceIn(0f, 1f),
            right = (cx + halfW).coerceIn(0f, 1f),
            bottom = groundPt.normY.coerceIn(0f, 1f)
        )
    }

    @Test
    fun `converges within 8cm for true camera heights 0_90m and 1_75m with roll and pitch`() {
        val baseParams = CalibrationParameters(
            setbackM = 0f,
            lateralOffsetM = 0f,
            heightOffsetM = 0f,
            radarHeightM = 0.90f,
            pitchDeg = 7.0f,
            yawDeg = 0.0f,
            rollDeg = 8.0f
        )
        val intrinsics = testIntrinsics(baseParams)

        val lowEstimator = OnlineCameraHeightEstimator(initialHeightM = 1.35f)
        val lowDet = syntheticObjectBox(baseParams, intrinsics, 0.5f, 8.0f, objHeightM = 1.70f, objWidthM = 0.55f, label = "person")
        val lowIpm = PrecomputedIpmTransform(
            baseParams, intrinsics,
            pitchDegOverride = 7.0f, rollDegOverride = 8.0f, yawDegOverride = 0f,
            heightMOverride = lowEstimator.estimatedHeightM, zeroOffsets = true
        )
        for (i in 0 until 15) {
            lowEstimator.update(listOf(lowDet), lowIpm, i * 100_000_000L)
        }
        assertEquals(0.90f, lowEstimator.estimatedHeightM, 0.08f)

        val highParams = baseParams.copy(radarHeightM = 1.75f, pitchDeg = 10.0f, rollDeg = -6.0f)
        val highEstimator = OnlineCameraHeightEstimator(initialHeightM = 1.35f)
        val highDet = syntheticObjectBox(highParams, intrinsics, -0.4f, 10.0f, objHeightM = 1.70f, objWidthM = 0.55f, label = "person")
        val highIpm = PrecomputedIpmTransform(
            highParams, intrinsics,
            pitchDegOverride = 10.0f, rollDegOverride = -6.0f, yawDegOverride = 0f,
            heightMOverride = highEstimator.estimatedHeightM, zeroOffsets = true
        )
        for (i in 0 until 15) {
            highEstimator.update(listOf(highDet), highIpm, i * 100_000_000L)
        }
        assertEquals(1.75f, highEstimator.estimatedHeightM, 0.08f)
    }

    @Test
    fun `rejects clipped or low-confidence boxes without corrupting height estimate`() {
        val params = CalibrationParameters(
            setbackM = 0f,
            lateralOffsetM = 0f,
            heightOffsetM = 0f,
            radarHeightM = 1.35f,
            pitchDeg = 7.0f,
            yawDeg = 0f,
            rollDeg = 0f
        )
        val ipm = PrecomputedIpmTransform(
            params, testIntrinsics(params),
            pitchDegOverride = 7.0f, rollDegOverride = 0f, yawDegOverride = 0f,
            heightMOverride = 1.35f, zeroOffsets = true
        )
        val estimator = OnlineCameraHeightEstimator(initialHeightM = 1.35f)

        val clippedTop = VisionDetection(0, "person", 0.90f, 0.45f, 0.01f, 0.55f, 0.80f)
        val clippedBot = VisionDetection(0, "person", 0.90f, 0.45f, 0.25f, 0.55f, 0.99f)
        val lowConf = VisionDetection(0, "person", 0.35f, 0.45f, 0.30f, 0.55f, 0.70f)

        estimator.update(listOf(clippedTop, clippedBot, lowConf), ipm, 100_000_000L)
        assertEquals(0, estimator.observationCount)
        assertEquals(1.35f, estimator.estimatedHeightM, 1e-4f)
    }
}
