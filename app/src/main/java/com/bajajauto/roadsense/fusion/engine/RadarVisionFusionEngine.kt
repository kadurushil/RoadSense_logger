package com.bajajauto.roadsense.fusion.engine

import com.bajajauto.roadsense.fusion.model.CalibrationParameters
import com.bajajauto.roadsense.fusion.model.FusedSceneSnapshot
import com.bajajauto.roadsense.fusion.model.FusedTrack
import com.bajajauto.roadsense.fusion.model.FusionTrackStatus
import com.bajajauto.roadsense.models.RadarFrame
import com.bajajauto.roadsense.models.RadarTrack
import com.bajajauto.roadsense.vision.VisionExtrinsicsMode
import com.bajajauto.roadsense.vision.VisionFrameResult
import com.bajajauto.roadsense.vision.tracking.VisionTrackStatus
import com.bajajauto.roadsense.vision.tracking.VisionTrackedObject
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.atan
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/**
 * Zero-GC 20 Hz Radar–Camera Track Fusion Engine (Phase 3).
 *
 * Associates 20 Hz TI AWR1843BOOST [RadarTrack]s with temporally propagated `CONFIRMED`/`COASTING`
 * [VisionTrackedObject]s across two domains:
 * 1. **Metric Ground Mahalanobis Gate** (`d²_ground <= 9.0` with radar + quadratic IPM sigmas).
 * 2. **Normalized Camera Reprojection Gate** (projects radar ground & body anchors into active
 *    video `[0..1]^2` space and verifies overlap within a 15%-padded vision bounding box).
 *
 * Maintains per-`tid` temporal hysteresis in a fixed-size slot pool:
 * - `>= 2` consecutive matches -> [FusionTrackStatus.CONFIRMED_FUSED] (latched up to 3 frames / 150 ms).
 * - `>= 8` unmatched frames inside reliable camera FOV (`4..35 m`, `|az| < HFOV/2 - 6°`) ->
 *   [FusionTrackStatus.RADAR_CLUTTER_SUPPRESSED].
 */
class RadarVisionFusionEngine {

    companion object {
        const val MAX_RADAR_TRACKS = 64
        const val MAX_VISION_TRACKS = 24
        const val MAX_HISTORY_SLOTS = 64

        const val MAX_SYNC_DELTA_MS = 350f
        const val MIN_EXTRAP_SEC = -0.05f
        const val MAX_EXTRAP_SEC = 0.35f

        const val CONFIRM_MATCH_FRAMES = 2
        const val FUSED_GRACE_MISS_FRAMES = 3
        const val CLUTTER_SUPPRESS_FRAMES = 8
        const val HISTORY_EVICT_FRAMES = 20L

        const val RELIABLE_FOV_MIN_Y_M = 4.0f
        const val RELIABLE_FOV_MAX_Y_M = 35.0f
        const val RELIABLE_FOV_EDGE_MARGIN_DEG = 6.0f

        private const val MAX_GROUND_MAHAL_SQ = 9.0f
        private const val BOX_PAD_FRAC = 0.15f
        private const val BOX_PAD_MIN_NORM = 0.025f
        private const val LONG_RANGE_RESCUE_Y_M = 28.0f
        private const val RESCUE_MAX_REPROJ_SCORE = 0.65f
        private const val RESCUE_COST_PENALTY = 0.35f
        private const val CONTINUITY_BONUS = 0.10f
        private const val INVALID_COST = Float.MAX_VALUE
        private const val RAD_TO_DEG = (180.0 / PI).toFloat()
    }

    private class TidHistorySlot {
        var active = false
        var tid = -1
        var lastMatchedVisionId = -1
        var lastSemanticLabel: String? = null
        var lastVisionConfidence = 0f
        var matchStreak = 0
        var graceMissCount = 0
        var isFusedLatched = false
        var unmatchedInFovStreak = 0
        var lastSeenSeq = 0L

        fun clear() {
            active = false
            tid = -1
            lastMatchedVisionId = -1
            lastSemanticLabel = null
            lastVisionConfidence = 0f
            matchStreak = 0
            graceMissCount = 0
            isFusedLatched = false
            unmatchedInFovStreak = 0
            lastSeenSeq = 0L
        }
    }

    private val historySlots = Array(MAX_HISTORY_SLOTS) { TidHistorySlot() }
    private val eligibleVision = arrayOfNulls<VisionTrackedObject>(MAX_VISION_TRACKS)
    private val visionX = FloatArray(MAX_VISION_TRACKS)
    private val visionY = FloatArray(MAX_VISION_TRACKS)
    private val visionBoxes = FloatArray(MAX_VISION_TRACKS * 4)

    private val costMatrix = FloatArray(MAX_RADAR_TRACKS * MAX_VISION_TRACKS)
    private val mahalMatrix = FloatArray(MAX_RADAR_TRACKS * MAX_VISION_TRACKS)
    private val reprojMatrix = FloatArray(MAX_RADAR_TRACKS * MAX_VISION_TRACKS)

    private val radarMatchVisionIdx = IntArray(MAX_RADAR_TRACKS)
    private val visionMatched = BooleanArray(MAX_VISION_TRACKS)
    private val uvBase = FloatArray(2)
    private val uvBody = FloatArray(2)

    private var fuseSeq = 0L

    // Per-frame precomputed R = R_roll * R_pitch * R_yaw + normalized active video intrinsics
    private var r00 = 1f; private var r01 = 0f; private var r02 = 0f
    private var r10 = 0f; private var r11 = 1f; private var r12 = 0f
    private var r20 = 0f; private var r21 = 0f; private var r22 = 1f
    private var latOff = 0f; private var setOff = 0f; private var hOff = 0f; private var roadZ = -0.95f
    private var fxNorm = 0.77f; private var fyNorm = 1.37f; private var cxNorm = 0.5f; private var cyNorm = 0.5f
    private var halfHfovReliableDeg = 26f
    private var hasValidCameraModel = false

    fun reset() {
        for (i in 0 until MAX_HISTORY_SLOTS) {
            historySlots[i].clear()
        }
        fuseSeq = 0L
    }

    fun fuse(
        radarFrame: RadarFrame?,
        visionResult: VisionFrameResult?,
        calibrationParams: CalibrationParameters,
        intrinsics: CameraIntrinsics?,
        isVisionLiveActive: Boolean,
        extrinsicsMode: VisionExtrinsicsMode = VisionExtrinsicsMode.MOUNTED_CALIBRATED,
        confirmedTracksOnly: Boolean = false
    ): FusedSceneSnapshot {
        val startNs = System.nanoTime()
        fuseSeq++

        val radarTracks = radarFrame?.tracks ?: emptyList()
        val radarCount = min(radarTracks.size, MAX_RADAR_TRACKS)
        val radarMonoNs = radarFrame?.rawPacket?.hostTimestampNs ?: 0L
        val radarFrameNum = radarFrame?.header?.frameNumber ?: 0L

        val visionMonoNs = visionResult?.hostCaptureMonoNs ?: 0L
        val timeDeltaMs = if (radarMonoNs > 0L && visionMonoNs > 0L) {
            (radarMonoNs - visionMonoNs) * 1e-6f
        } else {
            Float.NaN
        }

        // Determine if Vision is eligible for live sensor fusion (Mounted + Handheld ground-plane fusion)
        val inactiveReason: String? = when {
            !isVisionLiveActive -> "Vision OFF"
            visionResult == null -> "No Vision Frame"
            radarFrame != null && (!timeDeltaMs.isFinite() || abs(timeDeltaMs) > MAX_SYNC_DELTA_MS) ->
                "Stale >${MAX_SYNC_DELTA_MS.toInt()}ms"
            else -> null
        }
        val isVisionLinked = inactiveReason == null
        // Clutter suppression ([CLUT]) requires calibrated Mounted camera extrinsics;
        // in Handheld mode panning the phone away must never mark real radar tracks as clutter.
        val allowClutterSuppression = extrinsicsMode == VisionExtrinsicsMode.MOUNTED_CALIBRATED

        if (!isVisionLinked && radarFrame != null) {
            // Clear accumulated clutter/match streaks whenever Vision drops offline
            resetHistoryOnUnlinked()
        }

        // Prepare camera projection model once per frame
        prepareCameraModel(calibrationParams, intrinsics)

        // Filter & propagate eligible Vision tracks (CONFIRMED / COASTING only)
        var visionCount = 0
        if (isVisionLinked && visionResult != null) {
            val dtSec = if (timeDeltaMs.isFinite()) {
                (timeDeltaMs * 1e-3f).coerceIn(MIN_EXTRAP_SEC, MAX_EXTRAP_SEC)
            } else {
                0f
            }
            val rawVisTracks = visionResult.tracks
            for (i in rawVisTracks.indices) {
                if (visionCount >= MAX_VISION_TRACKS) break
                val vt = rawVisTracks[i]
                if (vt.status == VisionTrackStatus.TENTATIVE) continue
                eligibleVision[visionCount] = vt
                visionX[visionCount] = vt.xM + vt.vxMps * dtSec
                visionY[visionCount] = (vt.yM + vt.vyMps * dtSec).coerceAtLeast(0.5f)
                val bOff = visionCount * 4
                val dxNorm = vt.boxVxNormPerSec * dtSec
                val dyNorm = vt.boxVyNormPerSec * dtSec
                visionBoxes[bOff] = (vt.left + dxNorm).coerceIn(0f, 1f)
                visionBoxes[bOff + 1] = (vt.top + dyNorm).coerceIn(0f, 1f)
                visionBoxes[bOff + 2] = (vt.right + dxNorm).coerceIn(0f, 1f)
                visionBoxes[bOff + 3] = (vt.bottom + dyNorm).coerceIn(0f, 1f)
                visionMatched[visionCount] = false
                visionCount++
            }
        }

        for (rIdx in 0 until radarCount) {
            radarMatchVisionIdx[rIdx] = -1
        }

        // Populate 2-domain cost matrix & solve greedy 1-to-1 assignment
        if (isVisionLinked && radarCount > 0 && visionCount > 0) {
            val dtAbsSec = if (timeDeltaMs.isFinite()) abs(timeDeltaMs * 1e-3f) else 0f
            for (rIdx in 0 until radarCount) {
                val rTrk = radarTracks[rIdx]
                val rowOff = rIdx * MAX_VISION_TRACKS
                val hist = findHistorySlot(rTrk.tid)
                val prevVisionId = hist?.lastMatchedVisionId ?: -1

                val hasBaseUv = hasValidCameraModel && projectToNormVideo(rTrk.x, rTrk.y, roadZ, uvBase)
                val hasBodyUv = hasValidCameraModel && projectToNormVideo(rTrk.x, rTrk.y, roadZ + 0.80f, uvBody)

                val sigmaXR = max(0.45f, 0.035f * abs(rTrk.y))
                val sigmaYR = max(0.35f, 0.015f * abs(rTrk.y))
                val sigmaXR2 = sigmaXR * sigmaXR
                val sigmaYR2 = sigmaYR * sigmaYR

                for (vIdx in 0 until visionCount) {
                    val vTrk = eligibleVision[vIdx]!!
                    val idx = rowOff + vIdx

                    // Domain 1: Ground-plane Mahalanobis distance
                    var groundMahalSq = Float.POSITIVE_INFINITY
                    var groundPass = false
                    if (vTrk.hasGroundProjection) {
                        val dx = rTrk.x - visionX[vIdx]
                        val dy = rTrk.y - visionY[vIdx]
                        val sigXV = vTrk.sigmaXM + 0.35f * dtAbsSec
                        val sigYV = vTrk.sigmaYM + 0.50f * dtAbsSec
                        groundMahalSq = (dx * dx) / (sigmaXR2 + sigXV * sigXV) +
                            (dy * dy) / (sigmaYR2 + sigYV * sigYV)
                        val maxDx = max(2.2f, 0.12f * rTrk.y)
                        val maxDy = max(5.0f, 0.35f * rTrk.y)
                        groundPass = groundMahalSq <= MAX_GROUND_MAHAL_SQ &&
                            abs(dx) <= maxDx &&
                            abs(dy) <= maxDy
                    }

                    // Domain 2: Normalized camera image reprojection overlap
                    var reprojScore = Float.POSITIVE_INFINITY
                    var reprojPass = false
                    if (hasBaseUv || hasBodyUv) {
                        val bOff = vIdx * 4
                        val bL = visionBoxes[bOff]
                        val bT = visionBoxes[bOff + 1]
                        val bR = visionBoxes[bOff + 2]
                        val bB = visionBoxes[bOff + 3]
                        val bW = (bR - bL).coerceAtLeast(0.01f)
                        val bH = (bB - bT).coerceAtLeast(0.01f)
                        val padU = max(BOX_PAD_MIN_NORM, BOX_PAD_FRAC * bW)
                        val padV = max(BOX_PAD_MIN_NORM, BOX_PAD_FRAC * bH)
                        val bCx = (bL + bR) * 0.5f
                        val bCy = (bT + bB) * 0.5f

                        if (hasBaseUv &&
                            uvBase[0] in (bL - padU)..(bR + padU) &&
                            uvBase[1] in (bT - padV)..(bB + padV)
                        ) {
                            val du = abs(uvBase[0] - bCx) / (bW * 0.5f + padU)
                            val dv = abs(uvBase[1] - bB) / (bH * 0.5f + padV)
                            reprojScore = min(reprojScore, hypot(du, dv * 0.7f).coerceAtMost(1.0f))
                            reprojPass = true
                        }
                        if (hasBodyUv &&
                            uvBody[0] in (bL - padU)..(bR + padU) &&
                            uvBody[1] in (bT - padV)..(bB + padV)
                        ) {
                            val du = abs(uvBody[0] - bCx) / (bW * 0.5f + padU)
                            val dv = abs(uvBody[1] - bCy) / (bH * 0.5f + padV)
                            reprojScore = min(reprojScore, hypot(du, dv).coerceAtMost(1.0f))
                            reprojPass = true
                        }
                    }

                    mahalMatrix[idx] = groundMahalSq
                    reprojMatrix[idx] = reprojScore

                    var cost = INVALID_COST
                    if (groundPass && reprojPass && allowClutterSuppression) {
                        // Best case: both 3D ground BEV and calibrated camera reprojection agree
                        cost = 0.55f * (groundMahalSq / MAX_GROUND_MAHAL_SQ) + 0.45f * reprojScore
                    } else if (groundPass) {
                        // Ground-primary fusion: if 3D BEV positions agree, fuse directly even if
                        // lollipop reprojection misses (e.g. Handheld mode, bench offsets, or occlusion)
                        cost = 0.30f + 0.65f * (groundMahalSq / MAX_GROUND_MAHAL_SQ)
                    } else if (allowClutterSuppression &&
                        reprojPass &&
                        reprojScore <= RESCUE_MAX_REPROJ_SCORE &&
                        (vTrk.isBottomClipped || rTrk.y > LONG_RANGE_RESCUE_Y_M || !vTrk.hasGroundProjection)
                    ) {
                        // Long-range / bottom-clipped rescue when Mounted camera angle confirms radar track
                        cost = RESCUE_COST_PENALTY + 0.65f * reprojScore
                    }

                    if (cost < INVALID_COST && prevVisionId == vTrk.trackId) {
                        cost = (cost - CONTINUITY_BONUS).coerceAtLeast(0f)
                    }
                    costMatrix[idx] = cost
                }
            }

            // Greedy 1-to-1 minimum-cost assignment
            while (true) {
                var bestCost = INVALID_COST
                var bestR = -1
                var bestV = -1
                for (rIdx in 0 until radarCount) {
                    if (radarMatchVisionIdx[rIdx] >= 0) continue
                    val rowOff = rIdx * MAX_VISION_TRACKS
                    for (vIdx in 0 until visionCount) {
                        if (visionMatched[vIdx]) continue
                        val c = costMatrix[rowOff + vIdx]
                        if (c < bestCost) {
                            bestCost = c
                            bestR = rIdx
                            bestV = vIdx
                        }
                    }
                }
                if (bestR < 0 || bestV < 0) break
                radarMatchVisionIdx[bestR] = bestV
                visionMatched[bestV] = true
            }
        }

        // Build fused track list & O(1) lookup maps
        val fusedList = ArrayList<FusedTrack>(radarCount + visionCount)
        val radarMap = HashMap<Int, FusedTrack>(radarCount * 2 + 1)
        val visionMap = HashMap<Int, FusedTrack>(visionCount * 2 + 1)
        var confirmedFusedCount = 0
        var clutterSuppressedCount = 0
        var radarOnlyCount = 0
        var visionOnlyCount = 0

        for (rIdx in 0 until radarCount) {
            val rTrk = radarTracks[rIdx]
            val matchedVIdx = radarMatchVisionIdx[rIdx]
            val slot = getOrCreateHistorySlot(rTrk.tid)
            slot.lastSeenSeq = fuseSeq

            val status: FusionTrackStatus
            var matchedVisionId: Int? = null
            var semanticLabel: String? = null
            var visionConf = 0f
            var mahal = Float.NaN
            var reproj = Float.NaN

            if (isVisionLinked && matchedVIdx >= 0) {
                val vTrk = eligibleVision[matchedVIdx]!!
                slot.matchStreak = (slot.matchStreak + 1).coerceAtMost(100)
                slot.unmatchedInFovStreak = 0
                slot.graceMissCount = 0
                slot.lastMatchedVisionId = vTrk.trackId
                slot.lastSemanticLabel = vTrk.label
                slot.lastVisionConfidence = vTrk.confidence
                if (slot.matchStreak >= CONFIRM_MATCH_FRAMES) {
                    slot.isFusedLatched = true
                }
                matchedVisionId = vTrk.trackId
                semanticLabel = vTrk.label
                visionConf = vTrk.confidence
                val cellIdx = rIdx * MAX_VISION_TRACKS + matchedVIdx
                mahal = mahalMatrix[cellIdx]
                reproj = reprojMatrix[cellIdx]

                status = if (slot.isFusedLatched) {
                    FusionTrackStatus.CONFIRMED_FUSED
                } else {
                    FusionTrackStatus.RADAR_ONLY_PASSIVE
                }
            } else if (isVisionLinked) {
                if (slot.isFusedLatched && slot.graceMissCount < FUSED_GRACE_MISS_FRAMES) {
                    // Hold fused status briefly across single-frame detector blinks
                    slot.graceMissCount++
                    status = FusionTrackStatus.CONFIRMED_FUSED
                    matchedVisionId = slot.lastMatchedVisionId.takeIf { it >= 0 }
                    semanticLabel = slot.lastSemanticLabel
                    visionConf = slot.lastVisionConfidence
                } else {
                    slot.isFusedLatched = false
                    slot.matchStreak = 0
                    slot.graceMissCount = 0
                    slot.lastMatchedVisionId = -1
                    val inReliableFov = allowClutterSuppression && isInsideReliableVisionFov(rTrk)
                    if (inReliableFov) {
                        slot.unmatchedInFovStreak = (slot.unmatchedInFovStreak + 1).coerceAtMost(1000)
                    } else {
                        slot.unmatchedInFovStreak = 0
                    }
                    status = if (inReliableFov && slot.unmatchedInFovStreak >= CLUTTER_SUPPRESS_FRAMES) {
                        FusionTrackStatus.RADAR_CLUTTER_SUPPRESSED
                    } else {
                        FusionTrackStatus.RADAR_ONLY_PASSIVE
                    }
                }
            } else {
                status = FusionTrackStatus.RADAR_ONLY_PASSIVE
            }

            when (status) {
                FusionTrackStatus.CONFIRMED_FUSED -> confirmedFusedCount++
                FusionTrackStatus.RADAR_CLUTTER_SUPPRESSED -> clutterSuppressedCount++
                FusionTrackStatus.RADAR_ONLY_PASSIVE -> radarOnlyCount++
                FusionTrackStatus.VISION_ONLY -> Unit
            }

            val fused = FusedTrack(
                status = status,
                radarTrackId = rTrk.tid,
                radarTrackIndex = rIdx,
                visionTrackId = matchedVisionId,
                semanticLabel = semanticLabel,
                visionConfidence = visionConf,
                xM = rTrk.x,
                yM = rTrk.y,
                vxMps = rTrk.vx,
                vyMps = rTrk.vy,
                rangeM = hypot(rTrk.x, rTrk.y),
                ttcSec = computeRadarTtcSec(rTrk),
                isStationary = rTrk.isStationary,
                isConfirmedOrCoasted = rTrk.isConfirmedOrCoasted,
                matchStreak = slot.matchStreak,
                unmatchedInFovStreak = slot.unmatchedInFovStreak,
                groundMahalSq = mahal,
                reprojScore = reproj
            )
            fusedList.add(fused)
            radarMap[rTrk.tid] = fused
            if (matchedVisionId != null && status == FusionTrackStatus.CONFIRMED_FUSED) {
                visionMap[matchedVisionId] = fused
            }
        }

        // Emit unmatched Vision tracks as VISION_ONLY
        for (vIdx in 0 until visionCount) {
            if (visionMatched[vIdx]) {
                // If matched on frame 1 (matchStreak == 1, not yet CONFIRMED_FUSED), don't duplicate
                continue
            }
            val vt = eligibleVision[vIdx]!!
            visionOnlyCount++
            val fused = FusedTrack(
                status = FusionTrackStatus.VISION_ONLY,
                radarTrackId = null,
                radarTrackIndex = -1,
                visionTrackId = vt.trackId,
                semanticLabel = vt.label,
                visionConfidence = vt.confidence,
                xM = visionX[vIdx],
                yM = visionY[vIdx],
                vxMps = vt.vxMps,
                vyMps = vt.vyMps,
                rangeM = if (vt.hasGroundProjection) hypot(visionX[vIdx], visionY[vIdx]) else vt.rangeM,
                ttcSec = vt.ttcSec,
                isStationary = vt.speedMps < 0.6f,
                isConfirmedOrCoasted = true
            )
            fusedList.add(fused)
            visionMap[vt.trackId] = fused
        }

        // Evict stale history slots
        evictStaleHistory()

        val fcwDecision = FusionFcwEvaluator.evaluate(
            fusedTracks = fusedList,
            radarFrame = radarFrame,
            isVisionLinked = isVisionLinked,
            confirmedTracksOnly = confirmedTracksOnly
        )

        val computeMs = (System.nanoTime() - startNs) * 1e-6f
        return FusedSceneSnapshot(
            radarFrameNumber = radarFrameNum,
            radarTimestampNs = radarMonoNs,
            visionTimestampNs = visionMonoNs,
            timeDeltaMs = if (timeDeltaMs.isFinite()) timeDeltaMs else 0f,
            isVisionLinked = isVisionLinked,
            inactiveReason = inactiveReason,
            fusedTracks = fusedList,
            radarStatusByTid = radarMap,
            visionStatusById = visionMap,
            fcwDecision = fcwDecision,
            confirmedFusedCount = confirmedFusedCount,
            clutterSuppressedCount = clutterSuppressedCount,
            radarOnlyCount = radarOnlyCount,
            visionOnlyCount = visionOnlyCount,
            fusionComputeMs = computeMs
        )
    }

    private fun isInsideReliableVisionFov(track: RadarTrack): Boolean {
        if (track.y < RELIABLE_FOV_MIN_Y_M || track.y > RELIABLE_FOV_MAX_Y_M) return false
        val azDeg = abs(atan2(track.x.toDouble(), track.y.toDouble()).toFloat() * RAD_TO_DEG)
        return azDeg < halfHfovReliableDeg
    }

    private fun computeRadarTtcSec(track: RadarTrack): Float {
        if (track.ttiSec.isFinite() && track.ttiSec > 0f && track.ttiSec < 99f) {
            return track.ttiSec
        }
        return if (track.vy < -0.3f && track.y > 0.5f) {
            (track.y / -track.vy).coerceAtMost(99.9f)
        } else {
            Float.POSITIVE_INFINITY
        }
    }

    private fun prepareCameraModel(params: CalibrationParameters, intrinsics: CameraIntrinsics?) {
        latOff = params.lateralOffsetM
        setOff = params.setbackM
        hOff = params.heightOffsetM
        roadZ = -abs(params.radarHeightM.takeIf { it > 0.1f } ?: 0.95f)

        val pitchRad = Math.toRadians(params.effectivePitchDeg.toDouble()).toFloat()
        val yawRad = Math.toRadians(params.effectiveYawDeg.toDouble()).toFloat()
        val rollRad = Math.toRadians(params.rollDeg.toDouble()).toFloat()

        val cosY = cos(yawRad); val sinY = sin(yawRad)
        val cosP = cos(pitchRad); val sinP = sin(pitchRad)
        val cosR = cos(rollRad); val sinR = sin(rollRad)

        r00 = cosY * cosR - sinY * sinP * sinR
        r01 = cosP * sinR
        r02 = -sinY * cosR - cosY * sinP * sinR

        r10 = -cosY * sinR - sinY * sinP * cosR
        r11 = cosP * cosR
        r12 = sinY * sinR - cosY * sinP * cosR

        r20 = sinY * cosP
        r21 = sinP
        r22 = cosY * cosP

        val refW = params.streamWidth.coerceAtLeast(1).toFloat()
        val refH = params.streamHeight.coerceAtLeast(1).toFloat()

        if (intrinsics != null && intrinsics.videoWidth > 1f && intrinsics.videoHeight > 1f &&
            intrinsics.fx > 1f && intrinsics.fy > 1f
        ) {
            fxNorm = intrinsics.fx / intrinsics.videoWidth
            fyNorm = intrinsics.fy / intrinsics.videoHeight
            cxNorm = (intrinsics.cx - intrinsics.videoOffsetX) / intrinsics.videoWidth
            cyNorm = (intrinsics.cy - intrinsics.videoOffsetY) / intrinsics.videoHeight
            val hfovDeg = (2.0 * atan((intrinsics.videoWidth / (2.0 * intrinsics.fx))) * 180.0 / PI).toFloat()
            halfHfovReliableDeg = (hfovDeg * 0.5f - RELIABLE_FOV_EDGE_MARGIN_DEG).coerceAtLeast(5f)
            hasValidCameraModel = true
        } else {
            val safeFx = params.fx.takeIf { it > 1f } ?: (refW * 0.77f)
            val safeFy = params.fy.takeIf { it > 1f } ?: safeFx
            fxNorm = safeFx / refW
            fyNorm = safeFy / refH
            cxNorm = (params.cx.takeIf { it > 1f } ?: (refW * 0.5f)) / refW
            cyNorm = (params.cy.takeIf { it > 1f } ?: (refH * 0.5f)) / refH
            val hfovDeg = params.hfovDeg.takeIf { it > 10f } ?: 65.7f
            halfHfovReliableDeg = (hfovDeg * 0.5f - RELIABLE_FOV_EDGE_MARGIN_DEG).coerceAtLeast(5f)
            hasValidCameraModel = fxNorm > 0.05f && fyNorm > 0.05f
        }
    }

    private fun projectToNormVideo(
        xRadar: Float,
        yRadar: Float,
        targetHeightM: Float,
        outUv2: FloatArray
    ): Boolean {
        if (yRadar <= 0.2f) return false
        val x0 = xRadar - latOff
        val z0 = yRadar - setOff
        if (z0 <= 0.1f) return false
        val y0 = -(targetHeightM - hOff)

        val zCam = r20 * x0 + r21 * y0 + r22 * z0
        if (zCam <= 0.1f) return false

        val xCam = r00 * x0 + r01 * y0 + r02 * z0
        val yCam = r10 * x0 + r11 * y0 + r12 * z0

        val invZ = 1f / zCam
        outUv2[0] = fxNorm * (xCam * invZ) + cxNorm
        outUv2[1] = fyNorm * (yCam * invZ) + cyNorm
        return outUv2[0].isFinite() && outUv2[1].isFinite()
    }

    private fun findHistorySlot(tid: Int): TidHistorySlot? {
        for (i in 0 until MAX_HISTORY_SLOTS) {
            val s = historySlots[i]
            if (s.active && s.tid == tid) return s
        }
        return null
    }

    private fun getOrCreateHistorySlot(tid: Int): TidHistorySlot {
        var freeSlot: TidHistorySlot? = null
        var oldestSlot: TidHistorySlot = historySlots[0]
        for (i in 0 until MAX_HISTORY_SLOTS) {
            val s = historySlots[i]
            if (s.active && s.tid == tid) return s
            if (!s.active && freeSlot == null) freeSlot = s
            if (s.lastSeenSeq < oldestSlot.lastSeenSeq) oldestSlot = s
        }
        val target = freeSlot ?: oldestSlot
        target.clear()
        target.active = true
        target.tid = tid
        return target
    }

    private fun evictStaleHistory() {
        for (i in 0 until MAX_HISTORY_SLOTS) {
            val s = historySlots[i]
            if (s.active && (fuseSeq - s.lastSeenSeq) > HISTORY_EVICT_FRAMES) {
                s.clear()
            }
        }
    }

    private fun resetHistoryOnUnlinked() {
        for (i in 0 until MAX_HISTORY_SLOTS) {
            if (historySlots[i].active) {
                historySlots[i].clear()
            }
        }
    }
}
