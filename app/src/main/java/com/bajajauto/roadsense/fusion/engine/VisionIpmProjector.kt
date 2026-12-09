package com.bajajauto.roadsense.fusion.engine

import androidx.compose.runtime.Immutable
import com.bajajauto.roadsense.fusion.model.CalibrationParameters
import com.bajajauto.roadsense.vision.VisionDetection
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Metric ground-plane intersection result for a monocular camera detection
 * expressed in RoadSense's radar/vehicle coordinate frame:
 * - [xRadarM]: Lateral offset in meters (+right, -left)
 * - [yRadarM]: Longitudinal distance in meters (+forward)
 */
@Immutable
data class VisionGroundProjection(
    val xRadarM: Float,
    val yRadarM: Float,
    val rangeM: Float,
    val sigmaXM: Float,
    val sigmaYM: Float,
    val isBottomClipped: Boolean
)

/**
 * Precomputed 6-DOF Inverse Perspective Mapping (IPM) projector built once per frame.
 *
 * Exact analytical inverse (`R^T`) of [SpatialProjectionEngine.project2DRadarToScreen],
 * intersecting normalized optical rays from each bounding box's bottom-center road
 * contact point `(u_b, v_b)` with the road plane (`Z_world = 0`, `y0 = +H_cam`).
 */
class PrecomputedIpmTransform(
    params: CalibrationParameters,
    intrinsics: CameraIntrinsics? = null,
    imuPitchDeltaDeg: Float = 0f,
    pitchDegOverride: Float? = null,
    rollDegOverride: Float? = null,
    yawDegOverride: Float? = null,
    heightMOverride: Float? = null,
    zeroOffsets: Boolean = false,
    private val pitchSigmaRad: Float = 0f,
    private val heightSigmaM: Float = 0f
) {
    companion object {
        const val MIN_RANGE_M = 1.5f
        const val MAX_RANGE_M = 75.0f
        const val BOTTOM_CLIP_THRESHOLD = 0.985f
        private const val SIGMA_U_PX = 4.0f
        private const val SIGMA_V_PX = 4.0f
        private const val MIN_SIGMA_X_M = 0.25f
        private const val MIN_SIGMA_Y_M = 0.35f
        private const val HORIZON_RAY_EPS = 1e-4f
    }

    val effectiveHeightM: Float
    val effectivePitchRad: Float
    val effectiveRollRad: Float
    private val effectiveLatOffsetM: Float
    private val effectiveSetbackM: Float
    private val isValidGeometry: Boolean

    // Rows of R^T (= columns of SpatialProjectionEngine's R = R_roll * R_pitch * R_yaw)
    private val rt00: Float
    private val rt01: Float
    private val rt02: Float
    private val rt10: Float
    private val rt11: Float
    private val rt12: Float
    private val rt20: Float
    private val rt21: Float
    private val rt22: Float

    // Resolution-independent normalized intrinsics for active video bounds [0..1]
    val fxNorm: Float
    val fyNorm: Float
    val cxNorm: Float
    val cyNorm: Float
    val fxStreamPx: Float
    val fyStreamPx: Float

    init {
        val radarH = params.radarHeightM.takeIf { it > 0.1f } ?: 0.95f
        effectiveHeightM = heightMOverride ?: (radarH + params.heightOffsetM)
        effectiveLatOffsetM = if (zeroOffsets) 0f else params.lateralOffsetM
        effectiveSetbackM = if (zeroOffsets) 0f else params.setbackM

        val effPitchDeg = (pitchDegOverride ?: params.effectivePitchDeg) + imuPitchDeltaDeg
        val effYawDeg = yawDegOverride ?: params.effectiveYawDeg
        val effRollDeg = rollDegOverride ?: params.rollDeg

        effectivePitchRad = Math.toRadians(effPitchDeg.toDouble()).toFloat()
        val yawRad = Math.toRadians(effYawDeg.toDouble()).toFloat()
        effectiveRollRad = Math.toRadians(effRollDeg.toDouble()).toFloat()

        val cosY = cos(yawRad)
        val sinY = sin(yawRad)
        val cosP = cos(effectivePitchRad)
        val sinP = sin(effectivePitchRad)
        val cosR = cos(effectiveRollRad)
        val sinR = sin(effectiveRollRad)

        // Forward R = R_roll * R_pitch * R_yaw
        val r00 = cosY * cosR - sinY * sinP * sinR
        val r01 = cosP * sinR
        val r02 = -sinY * cosR - cosY * sinP * sinR

        val r10 = -cosY * sinR - sinY * sinP * cosR
        val r11 = cosP * cosR
        val r12 = sinY * sinR - cosY * sinP * cosR

        val r20 = sinY * cosP
        val r21 = sinP
        val r22 = cosY * cosP

        // Transpose R^T
        rt00 = r00; rt01 = r10; rt02 = r20
        rt10 = r01; rt11 = r11; rt12 = r21
        rt20 = r02; rt21 = r12; rt22 = r22

        val refStreamW = params.streamWidth.coerceAtLeast(1).toFloat()
        val refStreamH = params.streamHeight.coerceAtLeast(1).toFloat()

        if (intrinsics != null && intrinsics.videoWidth > 1f && intrinsics.videoHeight > 1f &&
            intrinsics.fx > 1f && intrinsics.fy > 1f
        ) {
            fxNorm = intrinsics.fx / intrinsics.videoWidth
            fyNorm = intrinsics.fy / intrinsics.videoHeight
            cxNorm = (intrinsics.cx - intrinsics.videoOffsetX) / intrinsics.videoWidth
            cyNorm = (intrinsics.cy - intrinsics.videoOffsetY) / intrinsics.videoHeight
            fxStreamPx = fxNorm * refStreamW
            fyStreamPx = fyNorm * refStreamH
        } else {
            val safeFx = params.fx.takeIf { it > 1f } ?: (refStreamW * 0.77f)
            val safeFy = params.fy.takeIf { it > 1f } ?: safeFx
            fxNorm = safeFx / refStreamW
            fyNorm = safeFy / refStreamH
            cxNorm = (params.cx.takeIf { it > 1f } ?: (refStreamW * 0.5f)) / refStreamW
            cyNorm = (params.cy.takeIf { it > 1f } ?: (refStreamH * 0.5f)) / refStreamH
            fxStreamPx = safeFx
            fyStreamPx = safeFy
        }

        isValidGeometry = effectiveHeightM > 0.2f && fxNorm > 0.05f && fyNorm > 0.05f
    }

    /**
     * Exact normalized vertical horizon coordinate `vNorm` at normalized horizontal coordinate [uNorm],
     * solved directly from `d0y = rt10 * rayX + rt11 * rayY + rt12 = 0`.
     */
    fun normalizedHorizonVAt(uNorm: Float): Float? {
        if (kotlin.math.abs(rt11) < 1e-4f) return null
        val rayX = (uNorm - cxNorm) / fxNorm
        val rayYHor = -(rt10 * rayX + rt12) / rt11
        return cyNorm + fyNorm * rayYHor
    }

    /**
     * Projects the bottom-center contact patch `((left+right)/2, bottom)` of a normalized [VisionDetection]
     * onto the vehicle ground plane.
     */
    fun projectNormalizedBottomCenter(det: VisionDetection): VisionGroundProjection? {
        val uNorm = (det.left + det.right) * 0.5f
        val vNorm = det.bottom
        return projectNormalizedBottomCenter(uNorm, vNorm)
    }

    /**
     * Projects a normalized active-video coordinate `(uNorm, vNorm)` in `[0..1]^2`
     * onto the road plane (`Z_world = 0`).
     */
    fun projectNormalizedBottomCenter(uNorm: Float, vNorm: Float): VisionGroundProjection? {
        if (!isValidGeometry || !uNorm.isFinite() || !vNorm.isFinite()) return null

        val rayX = (uNorm - cxNorm) / fxNorm
        val rayY = (vNorm - cyNorm) / fyNorm

        // Rotate optical ray into unrotated base mounting frame (z_0 forward, x_0 right, y_0 down)
        val d0x = rt00 * rayX + rt01 * rayY + rt02
        val d0y = rt10 * rayX + rt11 * rayY + rt12
        val d0z = rt20 * rayX + rt21 * rayY + rt22

        // Must point downward toward asphalt (+y0 is down)
        if (d0y <= HORIZON_RAY_EPS) return null

        val scale = effectiveHeightM / d0y
        if (!scale.isFinite() || scale <= 0f) return null

        val xRadar = scale * d0x + effectiveLatOffsetM
        val yRadar = scale * d0z + effectiveSetbackM
        if (!xRadar.isFinite() || !yRadar.isFinite()) return null
        if (yRadar < MIN_RANGE_M || yRadar > MAX_RANGE_M) return null

        val isClipped = vNorm >= BOTTOM_CLIP_THRESHOLD
        val baseSigmaY = max(MIN_SIGMA_Y_M, (yRadar * yRadar / (fyStreamPx * effectiveHeightM)) * SIGMA_V_PX)
        val pitchTerm = if (pitchSigmaRad > 0f) (yRadar * yRadar / effectiveHeightM) * pitchSigmaRad else 0f
        val heightTerm = if (heightSigmaM > 0f) (yRadar / effectiveHeightM) * heightSigmaM else 0f
        val combinedSigmaY = sqrt(baseSigmaY * baseSigmaY + pitchTerm * pitchTerm + heightTerm * heightTerm)
        val sigmaY = if (isClipped) combinedSigmaY * 2.0f else combinedSigmaY
        val sigmaX = max(MIN_SIGMA_X_M, (yRadar / fxStreamPx) * SIGMA_U_PX)

        return VisionGroundProjection(
            xRadarM = xRadar,
            yRadarM = yRadar,
            rangeM = hypot(xRadar, yRadar),
            sigmaXM = sigmaX,
            sigmaYM = sigmaY,
            isBottomClipped = isClipped
        )
    }

    /**
     * Convenience helper projecting viewport pixel coordinates `(uPx, vPx)` on a `(viewW, viewH)` surface.
     */
    fun projectPixelBottomCenter(uPx: Float, vPx: Float, viewW: Int, viewH: Int): VisionGroundProjection? {
        if (viewW <= 0 || viewH <= 0) return null
        return projectNormalizedBottomCenter(uPx / viewW.toFloat(), vPx / viewH.toFloat())
    }
}

object VisionIpmProjector {
    fun projectNormalizedBottomCenter(
        det: VisionDetection,
        params: CalibrationParameters,
        intrinsics: CameraIntrinsics? = null,
        imuPitchDeltaDeg: Float = 0f
    ): VisionGroundProjection? =
        PrecomputedIpmTransform(params, intrinsics, imuPitchDeltaDeg).projectNormalizedBottomCenter(det)
}
