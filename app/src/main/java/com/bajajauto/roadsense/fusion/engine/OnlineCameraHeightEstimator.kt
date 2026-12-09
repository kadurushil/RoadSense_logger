package com.bajajauto.roadsense.fusion.engine

import com.bajajauto.roadsense.vision.VisionDetection
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.math.tan

data class VisionHeightPrior(
    val heightM: Float,
    val relativeCv: Float
)

object VisionHeightPriorTable {
    private val PERSON = VisionHeightPrior(heightM = 1.70f, relativeCv = 0.09f)
    private val CAR = VisionHeightPrior(heightM = 1.50f, relativeCv = 0.12f)
    private val MOTORCYCLE = VisionHeightPrior(heightM = 1.25f, relativeCv = 0.14f)
    private val BICYCLE = VisionHeightPrior(heightM = 1.55f, relativeCv = 0.15f)
    private val HEAVY_VEHICLE = VisionHeightPrior(heightM = 3.00f, relativeCv = 0.22f)

    fun lookup(label: String): VisionHeightPrior? = when (label.lowercase()) {
        "person" -> PERSON
        "car" -> CAR
        "motorcycle" -> MOTORCYCLE
        "bicycle" -> BICYCLE
        "bus", "truck" -> HEAVY_VEHICLE
        else -> null
    }
}

/**
 * Recursive 1D Huber-clamped Kalman estimator for handheld camera height above the road/floor
 * using Criminisi / Hoiem Horizon-Ratio Single-View Metrology:
 *
 * `H_cam = H_prior * (y2_bot - y2_horizon) / (y2_bot - y2_top)`
 *
 * Strictly gates out clipped, tiny, low-confidence, or horizon-grazing boxes.
 */
class OnlineCameraHeightEstimator(
    initialHeightM: Float = DEFAULT_INITIAL_HEIGHT_M
) {
    companion object {
        const val DEFAULT_INITIAL_HEIGHT_M = 1.35f
        const val MIN_HEIGHT_M = 0.45f
        const val MAX_HEIGHT_M = 2.40f

        private const val INITIAL_VARIANCE_M2 = 0.25f // σ_H = 0.50 m
        private const val MIN_VARIANCE_M2 = 0.01f     // σ_H floor = 0.10 m
        private const val MAX_VARIANCE_M2 = 0.30f
        private const val PROCESS_NOISE_M2_PER_SEC = 0.002f
        private const val HUBER_CLAMP_M = 0.22f

        private const val MIN_CONF = 0.55f
        private const val MIN_TOP_NORM = 0.04f
        private const val MAX_BOTTOM_NORM = 0.96f
        private const val MIN_SPAN_NORM = 0.08f
        private const val MIN_HORIZON_MARGIN = 0.03f
    }

    var estimatedHeightM: Float = initialHeightM.coerceIn(MIN_HEIGHT_M, MAX_HEIGHT_M)
        private set

    var varianceM2: Float = INITIAL_VARIANCE_M2
        private set

    val sigmaHM: Float
        get() = sqrt(varianceM2)

    var observationCount: Int = 0
        private set

    private var lastUpdateNs: Long = 0L

    fun reset(initialHeightM: Float = DEFAULT_INITIAL_HEIGHT_M) {
        estimatedHeightM = initialHeightM.coerceIn(MIN_HEIGHT_M, MAX_HEIGHT_M)
        varianceM2 = INITIAL_VARIANCE_M2
        observationCount = 0
        lastUpdateNs = 0L
    }

    /**
     * Updates height estimate from the current frame's unclipped ground-standing detections
     * using live gravity-aligned camera pitch & roll from [ipm].
     */
    fun update(
        detections: List<VisionDetection>,
        ipm: PrecomputedIpmTransform,
        timestampNs: Long
    ): Float {
        if (lastUpdateNs != 0L && timestampNs > lastUpdateNs) {
            val dtSec = ((timestampNs - lastUpdateNs) * 1e-9f).coerceIn(0f, 1.0f)
            varianceM2 = min(MAX_VARIANCE_M2, varianceM2 + PROCESS_NOISE_M2_PER_SEC * dtSec)
        }
        lastUpdateNs = timestampNs

        val cosR = cos(ipm.effectiveRollRad)
        val sinR = sin(ipm.effectiveRollRad)
        val y2Horizon = -tan(ipm.effectivePitchRad)

        for (i in detections.indices) {
            val det = detections[i]
            if (det.confidence < MIN_CONF) continue
            if (det.top < MIN_TOP_NORM || det.bottom > MAX_BOTTOM_NORM) continue
            val normH = det.bottom - det.top
            if (normH < MIN_SPAN_NORM) continue

            val prior = VisionHeightPriorTable.lookup(det.label) ?: continue

            val uCenter = (det.left + det.right) * 0.5f
            val rayX = (uCenter - ipm.cxNorm) / ipm.fxNorm
            val rayYTop = (det.top - ipm.cyNorm) / ipm.fyNorm
            val rayYBot = (det.bottom - ipm.cyNorm) / ipm.fyNorm

            // Roll-rectify camera rays to gravity-aligned optical frame (inverse R_roll^T)
            val y2Top = rayX * sinR + rayYTop * cosR
            val y2Bot = rayX * sinR + rayYBot * cosR

            val boxRaySpan = y2Bot - y2Top
            if (boxRaySpan < 0.04f) continue
            val botBelowHorizon = y2Bot - y2Horizon
            if (botBelowHorizon < MIN_HORIZON_MARGIN) continue

            val hObs = prior.heightM * (botBelowHorizon / boxRaySpan)
            if (!hObs.isFinite() || hObs < MIN_HEIGHT_M || hObs > MAX_HEIGHT_M) continue

            val rObsBase = (prior.heightM * prior.relativeCv)
            val boxNoiseScale = 1.0f + 0.05f / normH
            val rObs = rObsBase * rObsBase * boxNoiseScale

            val innov = (hObs - estimatedHeightM).coerceIn(-HUBER_CLAMP_M, HUBER_CLAMP_M)
            val k = varianceM2 / (varianceM2 + rObs)
            estimatedHeightM = (estimatedHeightM + k * innov).coerceIn(MIN_HEIGHT_M, MAX_HEIGHT_M)
            varianceM2 = ((1f - k) * varianceM2).coerceAtLeast(MIN_VARIANCE_M2)
            observationCount++
        }

        return estimatedHeightM
    }
}
