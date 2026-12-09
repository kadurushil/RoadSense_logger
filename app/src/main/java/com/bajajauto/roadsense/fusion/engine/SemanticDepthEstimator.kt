package com.bajajauto.roadsense.fusion.engine

import com.bajajauto.roadsense.vision.VisionDetection
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.sin
import kotlin.math.sqrt

data class SemanticDepthEstimate(
    val xRadarM: Float,
    val yRadarM: Float,
    val sigmaXM: Float,
    val sigmaYM: Float
)

/**
 * Class-prior pinhole depth estimator (`Z = f * H_prior / h_px`) and Inverse-Variance Weighted
 * (IVW) fusion combiner with geometric IPM for handheld dynamic camera motion.
 */
object SemanticDepthEstimator {

    private const val MIN_TOP_NORM = 0.02f
    private const val MAX_BOTTOM_NORM = 0.98f
    private const val MIN_SPAN_NORM = 0.03f
    private const val MIN_DEPTH_M = 1.2f
    private const val MAX_DEPTH_M = 75.0f

    fun estimateFromBoxHeight(det: VisionDetection, ipm: PrecomputedIpmTransform): SemanticDepthEstimate? {
        if (det.top < MIN_TOP_NORM || det.bottom > MAX_BOTTOM_NORM) return null
        if ((det.bottom - det.top) < MIN_SPAN_NORM) return null
        val prior = VisionHeightPriorTable.lookup(det.label) ?: return null

        val uCenter = (det.left + det.right) * 0.5f
        val rayX = (uCenter - ipm.cxNorm) / ipm.fxNorm
        val rayYTop = (det.top - ipm.cyNorm) / ipm.fyNorm
        val rayYBot = (det.bottom - ipm.cyNorm) / ipm.fyNorm

        val cosR = cos(ipm.effectiveRollRad)
        val sinR = sin(ipm.effectiveRollRad)

        val x2Center = rayX * cosR - ((rayYTop + rayYBot) * 0.5f) * sinR
        val y2Top = rayX * sinR + rayYTop * cosR
        val y2Bot = rayX * sinR + rayYBot * cosR

        val rectRaySpan = y2Bot - y2Top
        if (rectRaySpan < 0.02f) return null

        val cosP = cos(ipm.effectivePitchRad).coerceAtLeast(0.5f)
        val depthM = (prior.heightM * cosP) / rectRaySpan
        if (!depthM.isFinite() || depthM < MIN_DEPTH_M || depthM > MAX_DEPTH_M) return null

        val xM = depthM * x2Center
        val sigmaY = max(0.35f, depthM * prior.relativeCv)
        val sigmaX = max(0.25f, (depthM / ipm.fxStreamPx) * 4.0f + kotlin.math.abs(xM) * prior.relativeCv * 0.5f)

        return SemanticDepthEstimate(
            xRadarM = xM,
            yRadarM = depthM,
            sigmaXM = sigmaX,
            sigmaYM = sigmaY
        )
    }

    /**
     * Fuses geometric IPM with semantic height-prior pinhole depth using Inverse-Variance Weighting (IVW).
     * Automatically falls back 100% to semantic depth when near/above horizon, or 100% to IPM when
     * the bounding box top is clipped.
     */
    fun fuseIpmAndSemantic(det: VisionDetection, ipm: PrecomputedIpmTransform): VisionGroundProjection? {
        val ipmProj = ipm.projectNormalizedBottomCenter(det)
        val semProj = estimateFromBoxHeight(det, ipm)
        val isClipped = det.bottom >= PrecomputedIpmTransform.BOTTOM_CLIP_THRESHOLD

        if (ipmProj != null && semProj != null) {
            val wIpmY = 1.0f / max(0.04f, ipmProj.sigmaYM * ipmProj.sigmaYM)
            val wSemY = 1.0f / max(0.04f, semProj.sigmaYM * semProj.sigmaYM)
            val wSumY = wIpmY + wSemY
            val yFused = (ipmProj.yRadarM * wIpmY + semProj.yRadarM * wSemY) / wSumY
            val sigmaYFused = sqrt(1.0f / wSumY)

            val wIpmX = 1.0f / max(0.04f, ipmProj.sigmaXM * ipmProj.sigmaXM)
            val wSemX = 1.0f / max(0.04f, semProj.sigmaXM * semProj.sigmaXM)
            val wSumX = wIpmX + wSemX
            val xFused = (ipmProj.xRadarM * wIpmX + semProj.xRadarM * wSemX) / wSumX
            val sigmaXFused = sqrt(1.0f / wSumX)

            return VisionGroundProjection(
                xRadarM = xFused,
                yRadarM = yFused,
                rangeM = hypot(xFused, yFused),
                sigmaXM = sigmaXFused,
                sigmaYM = sigmaYFused,
                isBottomClipped = isClipped
            )
        }

        if (ipmProj != null) return ipmProj

        if (semProj != null) {
            return VisionGroundProjection(
                xRadarM = semProj.xRadarM,
                yRadarM = semProj.yRadarM,
                rangeM = hypot(semProj.xRadarM, semProj.yRadarM),
                sigmaXM = semProj.sigmaXM,
                sigmaYM = semProj.sigmaYM,
                isBottomClipped = isClipped
            )
        }

        return null
    }
}
