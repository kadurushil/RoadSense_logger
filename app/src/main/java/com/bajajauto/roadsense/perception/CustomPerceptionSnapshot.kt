package com.bajajauto.roadsense.perception

import androidx.compose.runtime.Immutable
import com.bajajauto.roadsense.models.RadarTrack

/**
 * Immutable per-frame output published by [RadarPerceptionWorker] from the shared C++17 core.
 *
 * Designed for lock-free consumption on `GLThread` (`RadarGlBevRenderer`) and lightweight
 * telemetry pills in Compose UI.
 */
@Immutable
data class CustomPerceptionSnapshot(
    val frameSeq: Long = 0L,
    val monoNs: Long = 0L,
    val tracks: List<RadarTrack> = emptyList(),
    /** Packed occupied DOGMa cells (`occ_prob >= 0.55`): 4 floats/cell = `(x_m, y_m, class_id, occ_prob)`. */
    val occupiedCellsFlat: FloatArray = FloatArray(0),
    val occupiedCellCount: Int = 0,
    /** 180 floats = `x_center[60]`, `x_left[60]`, `x_right[60]` for y = 1..60 m. */
    val corridorFlat: FloatArray = FloatArray(0),
    val procTimeUs: Float = 0f,
    val egoVxMps: Float = 0f,
    val egoVyMps: Float = 0f,
    val egoYawRateRadps: Float = 0f,
    val isStandstill: Boolean = false,
    val sourceTier: Int = 2,
    val leftWallMeanOffM: Float = -4.5f,
    val rightWallMeanOffM: Float = 4.5f,
    /** Packed SceneStructures: 10 floats/struct = (label, sidNum, cx, cy, lMaj, lMin, ang, area, eigRatio, minDCenter). */
    val structuresFlat: FloatArray = FloatArray(0),
    val structureCount: Int = 0,
    val deltaXM: Float = 0f,
    val deltaYM: Float = 0f,
    val deltaYawRad: Float = 0f,
    val ransacInlierRatio: Float = 0f,
    /** Class hint per track aligned 1:1 with [tracks] (0=UNK, 1=VEH, 2=VRU, 4=PARKED, 5=HAZARD, 6=POLE, 7=BARRIER). */
    val trackClassHints: IntArray = IntArray(0),
    val trackAdasZones: IntArray = IntArray(0),
    val trackSemanticSources: IntArray = IntArray(0),
    val trackZs: FloatArray = FloatArray(0),
    val trackClassConfidences: IntArray = IntArray(0)
) {
    val sourceTierLabel: String
        get() = when (sourceTier) {
            0 -> "CAN"
            1 -> "IMU"
            2 -> "RADAR"
            3 -> "ZUPT"
            else -> "RADAR"
        }

    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is CustomPerceptionSnapshot) return false
        return frameSeq == other.frameSeq &&
            monoNs == other.monoNs &&
            occupiedCellCount == other.occupiedCellCount &&
            procTimeUs == other.procTimeUs &&
            tracks == other.tracks
    }

    override fun hashCode(): Int {
        var result = frameSeq.hashCode()
        result = 31 * result + monoNs.hashCode()
        result = 31 * result + occupiedCellCount
        result = 31 * result + tracks.hashCode()
        return result
    }
}
