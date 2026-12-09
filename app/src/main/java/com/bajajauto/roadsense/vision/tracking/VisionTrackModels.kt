package com.bajajauto.roadsense.vision.tracking

import androidx.compose.runtime.Immutable
import kotlin.math.hypot

enum class VisionTrackStatus {
    TENTATIVE,
    CONFIRMED,
    COASTING
}

/**
 * Immutable snapshot of a monocular Kalman-tracked road object in metric Radar/Vehicle coordinates
 * paired with its smoothed normalized camera bounding box.
 */
@Immutable
data class VisionTrackedObject(
    val trackId: Int,
    val classId: Int,
    val label: String,
    val confidence: Float,
    val status: VisionTrackStatus,
    val left: Float,
    val top: Float,
    val right: Float,
    val bottom: Float,
    val boxVxNormPerSec: Float = 0f,
    val boxVyNormPerSec: Float = 0f,
    val hasGroundProjection: Boolean,
    val xM: Float,
    val yM: Float,
    val vxMps: Float,
    val vyMps: Float,
    val speedMps: Float,
    val headingRad: Float?,
    val rangeM: Float,
    val sigmaXM: Float,
    val sigmaYM: Float,
    val ttcSec: Float,
    val isBottomClipped: Boolean,
    val ageFrames: Int,
    val missedFrames: Int
) {
    /**
     * Constant-velocity box extrapolation in `[left, top, right, bottom]` format into [outRect4]
     * with zero heap allocations inside RenderNode Canvas draw scopes.
     */
    fun extrapolatedBox(dtSec: Float, outRect4: FloatArray) {
        val dt = dtSec.coerceIn(0f, 0.25f)
        val dx = boxVxNormPerSec * dt
        val dy = boxVyNormPerSec * dt
        outRect4[0] = (left + dx).coerceIn(0f, 1f)
        outRect4[1] = (top + dy).coerceIn(0f, 1f)
        outRect4[2] = (right + dx).coerceIn(0f, 1f)
        outRect4[3] = (bottom + dy).coerceIn(0f, 1f)
    }

    /**
     * Constant-velocity ground range extrapolation for smooth metric badge interpolation.
     */
    fun extrapolatedRangeM(dtSec: Float): Float {
        if (!hasGroundProjection) return rangeM
        val dt = dtSec.coerceIn(0f, 0.25f)
        val px = xM + vxMps * dt
        val py = (yM + vyMps * dt).coerceAtLeast(0.5f)
        return hypot(px, py)
    }
}
