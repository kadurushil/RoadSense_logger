package com.bajajauto.roadsense.fusion.model

import androidx.compose.runtime.Immutable
import java.util.Locale

/**
 * Display and clutter-filtering mode for Phase 3 Radar–Camera Sensor Fusion.
 *
 * - [RAW_RADAR]: Unfused baseline (Phase 2 behavior — raw radar + raw vision side-by-side).
 * - [FUSED_DIAGNOSTIC]: Highlights `CONFIRMED_FUSED` targets in emerald (`#00E676`), dims unfused
 *   `RADAR_ONLY_PASSIVE` tracks and hides their noisy ID text, and renders `RADAR_CLUTTER_SUPPRESSED`
 *   targets in very low opacity gray so stray radar rejection can be verified live.
 * - [FUSED_CLEAN]: Same unified fused view, completely hiding `RADAR_CLUTTER_SUPPRESSED` targets.
 */
enum class FusionDisplayMode(
    val shortLabel: String,
    val fullLabel: String
) {
    RAW_RADAR("Raw", "Raw Unfused"),
    FUSED_DIAGNOSTIC("Diag", "Fused + Clutter Diag"),
    FUSED_CLEAN("Clean", "Fused Clean");

    fun next(): FusionDisplayMode {
        val all = entries
        return all[(ordinal + 1) % all.size]
    }

    val isFusionActive: Boolean
        get() = this != RAW_RADAR
}

/**
 * Per-object sensor fusion classification output by [com.bajajauto.roadsense.fusion.engine.RadarVisionFusionEngine].
 */
enum class FusionTrackStatus {
    /** Radar track corroborated by a confirmed/coasting Vision vehicle across >= 2 frames. */
    CONFIRMED_FUSED,

    /** Radar track inside reliable camera FOV (4..35 m, |az| < HFOV/2 - 6°) for >= 8 frames with 0 visual matches. */
    RADAR_CLUTTER_SUPPRESSED,

    /** Radar track outside camera FOV, beyond reliable vision range, in grace window, or Vision inactive/Handheld. */
    RADAR_ONLY_PASSIVE,

    /** Confirmed/coasting Vision object with no matching radar track (monocular IPM range/velocity). */
    VISION_ONLY
}

/**
 * Multi-sensor Forward Collision Warning decision output by [com.bajajauto.roadsense.fusion.engine.FusionFcwEvaluator].
 */
enum class FusedFcwLevel {
    NONE,
    VISION_PRE_ALERT,
    RADAR_ONLY_FALLBACK,
    SUPPRESSED_CLUTTER_ALERT,
    WARNING_FUSED,
    CRITICAL_FUSED
}

/**
 * Unified fused perception track combining Radar kinematics (when available) with Vision semantics.
 */
@Immutable
data class FusedTrack(
    val status: FusionTrackStatus,
    val radarTrackId: Int?,
    val radarTrackIndex: Int = -1,
    val visionTrackId: Int?,
    val semanticLabel: String?,
    val visionConfidence: Float = 0f,
    val xM: Float,
    val yM: Float,
    val vxMps: Float,
    val vyMps: Float,
    val rangeM: Float,
    val ttcSec: Float,
    val isStationary: Boolean = false,
    val isConfirmedOrCoasted: Boolean = true,
    val matchStreak: Int = 0,
    val unmatchedInFovStreak: Int = 0,
    val groundMahalSq: Float = Float.NaN,
    val reprojScore: Float = Float.NaN
) {
    val shortClassTag: String
        get() = FusionLabels.shortTag(semanticLabel)
}

/**
 * Result of evaluating forward collision risk over a [FusedSceneSnapshot].
 */
@Immutable
data class FusedFcwDecision(
    val level: FusedFcwLevel = FusedFcwLevel.NONE,
    val targetTrackId: Int? = null,
    val targetLabel: String? = null,
    val rangeM: Float = Float.POSITIVE_INFINITY,
    val ttcSec: Float = Float.POSITIVE_INFINITY,
    val relativeVyMps: Float = 0f,
    val hardwareFcwStage: Int = 0,
    val reason: String = ""
) {
    val isActiveAlert: Boolean
        get() = level == FusedFcwLevel.CRITICAL_FUSED ||
            level == FusedFcwLevel.WARNING_FUSED ||
            level == FusedFcwLevel.RADAR_ONLY_FALLBACK ||
            level == FusedFcwLevel.VISION_PRE_ALERT
}

/**
 * Complete per-frame sensor fusion output consumed lock-free by Viewfinder overlays and OpenGL/Skia BEV renderers.
 */
@Immutable
data class FusedSceneSnapshot(
    val radarFrameNumber: Long,
    val radarTimestampNs: Long,
    val visionTimestampNs: Long,
    val timeDeltaMs: Float,
    val isVisionLinked: Boolean,
    val inactiveReason: String? = null,
    val fusedTracks: List<FusedTrack>,
    val radarStatusByTid: Map<Int, FusedTrack>,
    val visionStatusById: Map<Int, FusedTrack>,
    val fcwDecision: FusedFcwDecision,
    val confirmedFusedCount: Int,
    val clutterSuppressedCount: Int,
    val radarOnlyCount: Int,
    val visionOnlyCount: Int,
    val fusionComputeMs: Float
)

object FusionLabels {
    fun shortTag(label: String?): String {
        if (label.isNullOrBlank()) return "OBJ"
        return when (label.lowercase(Locale.US)) {
            "car" -> "CAR"
            "motorcycle" -> "MOTO"
            "bicycle" -> "BIKE"
            "truck" -> "TRK"
            "bus" -> "BUS"
            "person" -> "PER"
            else -> label.take(4).uppercase(Locale.US)
        }
    }
}
