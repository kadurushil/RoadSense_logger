package com.bajajauto.roadsense.fusion.engine

import com.bajajauto.roadsense.fusion.model.FusedFcwDecision
import com.bajajauto.roadsense.fusion.model.FusedFcwLevel
import com.bajajauto.roadsense.fusion.model.FusedTrack
import com.bajajauto.roadsense.fusion.model.FusionTrackStatus
import com.bajajauto.roadsense.models.RadarFcwAlert
import com.bajajauto.roadsense.models.RadarFrame
import kotlin.math.abs
import kotlin.math.hypot

/**
 * Multi-sensor Forward Collision Warning evaluator (Phase 3).
 *
 * Policy:
 * 1. **Rapid-Closing Fail-Safe:** A hardware `FCW Stage 2` alert with rapid closing speed
 *    (`vy < -3.0 m/s` and `TTC < 1.5 s`) is NEVER suppressed by the vision clutter gate.
 * 2. **Confirmed Fused Priority:** `CONFIRMED_FUSED` in-corridor targets (`|x| <= 1.8 m`) with
 *    `TTC < 1.8 s` (or hardware Stage 2) emit [FusedFcwLevel.CRITICAL_FUSED]; `TTC < 2.8 s`
 *    (or hardware Stage 1) emit [FusedFcwLevel.WARNING_FUSED].
 * 3. **Stray Clutter Suppression:** When hardware FCW fires on a track classified as
 *    [FusionTrackStatus.RADAR_CLUTTER_SUPPRESSED] (and not rapid-closing Stage 2 fail-safe),
 *    emits [FusedFcwLevel.SUPPRESSED_CLUTTER_ALERT].
 * 4. **Graceful Radar Fallback:** Hardware FCW on a [FusionTrackStatus.RADAR_ONLY_PASSIVE] track
 *    (outside camera FOV, >35 m, or Vision OFF/Handheld) preserves [FusedFcwLevel.RADAR_ONLY_FALLBACK].
 * 5. **Soft Vision Pre-Alert:** An unmatched `VISION_ONLY` confirmed object closing rapidly inside
 *    the ego corridor (`y < 20 m`, `TTC < 2.5 s`) emits [FusedFcwLevel.VISION_PRE_ALERT].
 */
object FusionFcwEvaluator {

    const val EGO_CORRIDOR_HALF_WIDTH_M = 1.80f
    const val CRITICAL_TTC_SEC = 1.80f
    const val WARNING_TTC_SEC = 2.80f
    const val VISION_PRE_ALERT_TTC_SEC = 2.50f
    const val VISION_PRE_ALERT_MAX_Y_M = 20.0f
    const val FAILSAFE_CLOSING_VY_MPS = -3.0f
    const val FAILSAFE_TTC_SEC = 1.50f

    fun evaluate(
        fusedTracks: List<FusedTrack>,
        radarFrame: RadarFrame?,
        isVisionLinked: Boolean,
        confirmedTracksOnly: Boolean = false
    ): FusedFcwDecision {
        val hwFcw = radarFrame?.canOutputs?.fcw
        val hwStage = hwFcw?.stage ?: 0
        val hwTargetTrack = if (hwFcw != null && hwStage > 0) {
            findHardwareFcwTrack(hwFcw, fusedTracks, confirmedTracksOnly)
        } else {
            null
        }

        // 1. Check Rapid-Closing Hardware Stage 2 Fail-Safe
        if (hwFcw != null && hwStage >= 2) {
            val evalVy = hwTargetTrack?.vyMps ?: hwFcw.targetVy
            val evalTtc = resolveTtcSec(hwTargetTrack, hwFcw)
            val evalRange = hwTargetTrack?.rangeM ?: hypot(hwFcw.targetX, hwFcw.targetY)
            val isRapidClosingFailSafe = evalVy < FAILSAFE_CLOSING_VY_MPS && evalTtc < FAILSAFE_TTC_SEC

            if (hwTargetTrack?.status == FusionTrackStatus.CONFIRMED_FUSED) {
                return FusedFcwDecision(
                    level = FusedFcwLevel.CRITICAL_FUSED,
                    targetTrackId = hwTargetTrack.radarTrackId,
                    targetLabel = hwTargetTrack.shortClassTag,
                    rangeM = evalRange,
                    ttcSec = evalTtc,
                    relativeVyMps = evalVy,
                    hardwareFcwStage = hwStage,
                    reason = "HW FCW S$hwStage corroborated by Vision (${hwTargetTrack.shortClassTag})"
                )
            }
            if (isRapidClosingFailSafe) {
                return FusedFcwDecision(
                    level = FusedFcwLevel.RADAR_ONLY_FALLBACK,
                    targetTrackId = hwTargetTrack?.radarTrackId ?: hwFcw.trackId.takeIf { it > 0 },
                    targetLabel = hwTargetTrack?.shortClassTag,
                    rangeM = evalRange,
                    ttcSec = evalTtc,
                    relativeVyMps = evalVy,
                    hardwareFcwStage = hwStage,
                    reason = "Fail-safe rapid-closing Stage 2 (never suppressed)"
                )
            }
        }

        // 2. Scan CONFIRMED_FUSED in-corridor tracks for kinematic or HW-backed Critical/Warning FCW
        var bestFusedCritical: FusedTrack? = null
        var bestFusedWarning: FusedTrack? = null
        for (i in fusedTracks.indices) {
            val trk = fusedTracks[i]
            if (trk.status != FusionTrackStatus.CONFIRMED_FUSED) continue
            if (confirmedTracksOnly && !trk.isConfirmedOrCoasted) continue
            val isHwMatch = hwTargetTrack != null && trk.radarTrackId == hwTargetTrack.radarTrackId
            val inCorridor = abs(trk.xM) <= EGO_CORRIDOR_HALF_WIDTH_M && trk.yM in 1.5f..60f

            val isCritical = (inCorridor && trk.vyMps < -0.5f && trk.ttcSec < CRITICAL_TTC_SEC) ||
                (isHwMatch && hwStage >= 2)
            val isWarning = (inCorridor && trk.vyMps < -0.5f && trk.ttcSec < WARNING_TTC_SEC) ||
                (isHwMatch && hwStage >= 1)

            if (isCritical) {
                if (bestFusedCritical == null || trk.ttcSec < bestFusedCritical.ttcSec) {
                    bestFusedCritical = trk
                }
            } else if (isWarning) {
                if (bestFusedWarning == null || trk.ttcSec < bestFusedWarning.ttcSec) {
                    bestFusedWarning = trk
                }
            }
        }

        if (bestFusedCritical != null) {
            return FusedFcwDecision(
                level = FusedFcwLevel.CRITICAL_FUSED,
                targetTrackId = bestFusedCritical.radarTrackId,
                targetLabel = bestFusedCritical.shortClassTag,
                rangeM = bestFusedCritical.rangeM,
                ttcSec = bestFusedCritical.ttcSec,
                relativeVyMps = bestFusedCritical.vyMps,
                hardwareFcwStage = hwStage,
                reason = "Fused critical closing target (${bestFusedCritical.shortClassTag})"
            )
        }
        if (bestFusedWarning != null) {
            return FusedFcwDecision(
                level = FusedFcwLevel.WARNING_FUSED,
                targetTrackId = bestFusedWarning.radarTrackId,
                targetLabel = bestFusedWarning.shortClassTag,
                rangeM = bestFusedWarning.rangeM,
                ttcSec = bestFusedWarning.ttcSec,
                relativeVyMps = bestFusedWarning.vyMps,
                hardwareFcwStage = hwStage,
                reason = "Fused warning closing target (${bestFusedWarning.shortClassTag})"
            )
        }

        // 3. Evaluate Hardware FCW against Clutter Gate vs Passive Radar Fallback
        if (hwFcw != null && hwStage > 0) {
            if (isVisionLinked && hwTargetTrack?.status == FusionTrackStatus.RADAR_CLUTTER_SUPPRESSED) {
                return FusedFcwDecision(
                    level = FusedFcwLevel.SUPPRESSED_CLUTTER_ALERT,
                    targetTrackId = hwTargetTrack.radarTrackId,
                    targetLabel = "CLUT",
                    rangeM = hwTargetTrack.rangeM,
                    ttcSec = resolveTtcSec(hwTargetTrack, hwFcw),
                    relativeVyMps = hwTargetTrack.vyMps,
                    hardwareFcwStage = hwStage,
                    reason = "HW FCW S$hwStage suppressed (0 vision matches in FOV for ${hwTargetTrack.unmatchedInFovStreak}f)"
                )
            }
            return FusedFcwDecision(
                level = FusedFcwLevel.RADAR_ONLY_FALLBACK,
                targetTrackId = hwTargetTrack?.radarTrackId ?: hwFcw.trackId.takeIf { it > 0 },
                targetLabel = null,
                rangeM = hwTargetTrack?.rangeM ?: hypot(hwFcw.targetX, hwFcw.targetY),
                ttcSec = resolveTtcSec(hwTargetTrack, hwFcw),
                relativeVyMps = hwTargetTrack?.vyMps ?: hwFcw.targetVy,
                hardwareFcwStage = hwStage,
                reason = if (isVisionLinked) {
                    "HW FCW S$hwStage on passive radar track (outside vision gate)"
                } else {
                    "HW FCW S$hwStage radar-only fallback"
                }
            )
        }

        // 4. Optional Soft Vision Pre-Alert (unmatched confirmed vehicle closing inside <20m corridor)
        if (isVisionLinked) {
            var bestVisionThreat: FusedTrack? = null
            for (i in fusedTracks.indices) {
                val trk = fusedTracks[i]
                if (trk.status != FusionTrackStatus.VISION_ONLY) continue
                if (abs(trk.xM) <= EGO_CORRIDOR_HALF_WIDTH_M &&
                    trk.yM in 1.5f..VISION_PRE_ALERT_MAX_Y_M &&
                    trk.vyMps < -0.8f &&
                    trk.ttcSec < VISION_PRE_ALERT_TTC_SEC
                ) {
                    if (bestVisionThreat == null || trk.ttcSec < bestVisionThreat.ttcSec) {
                        bestVisionThreat = trk
                    }
                }
            }
            if (bestVisionThreat != null) {
                return FusedFcwDecision(
                    level = FusedFcwLevel.VISION_PRE_ALERT,
                    targetTrackId = bestVisionThreat.visionTrackId,
                    targetLabel = bestVisionThreat.shortClassTag,
                    rangeM = bestVisionThreat.rangeM,
                    ttcSec = bestVisionThreat.ttcSec,
                    relativeVyMps = bestVisionThreat.vyMps,
                    hardwareFcwStage = 0,
                    reason = "Soft visual pre-alert (~${bestVisionThreat.shortClassTag} TTC ${"%.1f".format(bestVisionThreat.ttcSec)}s)"
                )
            }
        }

        return FusedFcwDecision()
    }

    private fun findHardwareFcwTrack(
        fcw: RadarFcwAlert,
        fusedTracks: List<FusedTrack>,
        confirmedTracksOnly: Boolean
    ): FusedTrack? {
        val targetId = fcw.trackId
        if (targetId > 0) {
            for (i in fusedTracks.indices) {
                val trk = fusedTracks[i]
                val tid = trk.radarTrackId ?: continue
                if (confirmedTracksOnly && !trk.isConfirmedOrCoasted) continue
                if (tid == targetId || (tid % 256) == targetId) return trk
            }
        }
        if (fcw.targetY > 0.5f) {
            var best: FusedTrack? = null
            var bestDist = Float.MAX_VALUE
            for (i in fusedTracks.indices) {
                val trk = fusedTracks[i]
                if (trk.radarTrackId == null) continue
                if (confirmedTracksOnly && !trk.isConfirmedOrCoasted) continue
                val d = hypot(trk.xM - fcw.targetX, trk.yM - fcw.targetY)
                if ((abs(trk.yM - fcw.targetY) < 4.0f || d < 5.0f) && d < bestDist) {
                    bestDist = d
                    best = trk
                }
            }
            return best
        }
        return null
    }

    private fun resolveTtcSec(track: FusedTrack?, hwFcw: RadarFcwAlert): Float {
        if (track != null && track.ttcSec.isFinite() && track.ttcSec > 0f) {
            return track.ttcSec
        }
        return if (hwFcw.ttcSec.isFinite() && hwFcw.ttcSec > 0f && hwFcw.ttcSec < 25.4f) {
            hwFcw.ttcSec
        } else {
            Float.POSITIVE_INFINITY
        }
    }
}
