package com.bajajauto.roadsense.vision.tracking

import com.bajajauto.roadsense.fusion.engine.PrecomputedIpmTransform
import com.bajajauto.roadsense.fusion.engine.VisionGroundProjection
import com.bajajauto.roadsense.vision.VisionDetection
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min

/**
 * Zero-GC monocular 2D ground-plane & image-space Kalman tracker.
 *
 * Uses decoupled 2×2 constant-velocity Kalman filters for lateral (`x`) and longitudinal (`y`)
 * ground coordinates driven by [VisionGroundProjection] uncertainties `(σ_x, σ_y)` plus tunable
 * acceleration process noise variances [DEFAULT_PROCESS_NOISE_X] and [DEFAULT_PROCESS_NOISE_Y].
 */
class VisionTrackManager(
    private val processNoiseX: Float = DEFAULT_PROCESS_NOISE_X,
    private val processNoiseY: Float = DEFAULT_PROCESS_NOISE_Y
) {
    companion object {
        const val MAX_TRACKS = 24
        const val MAX_DETS = 32

        /** Tunable lateral acceleration variance (m²/s⁴; σ_ax ≈ 1.1 m/s² for cut-ins). */
        const val DEFAULT_PROCESS_NOISE_X = 1.2f

        /** Tunable longitudinal acceleration variance (m²/s⁴; σ_ay ≈ 1.6 m/s² ≈ 0.16g braking/accel). */
        const val DEFAULT_PROCESS_NOISE_Y = 2.5f

        const val CONFIRM_MIN_HITS = 3
        const val CONFIRM_WINDOW_NS = 500_000_000L
        const val MAX_COAST_NS = 400_000_000L
        const val STALE_GAP_RESET_NS = 1_500_000_000L

        private const val MIN_IOU_GATE = 0.15f
        private const val MAX_GROUND_MAHAL_SQ = 9.0f
        private const val BOX_SMOOTH_ALPHA = 0.55f
        private const val MOVING_SPEED_MPS = 0.6f
        private const val HEADING_EMA_ALPHA = 0.35f
        private const val INVALID_COST = Float.MAX_VALUE
        private const val TWO_PI = (2.0 * PI).toFloat()
    }

    private class TrackSlot {
        var active = false
        var trackId = 0
        var classId = 0
        var label = ""
        var confidence = 0f
        var status = VisionTrackStatus.TENTATIVE

        // Image bbox center-size + smoothed velocity
        var cx = 0f
        var cy = 0f
        var w = 0f
        var h = 0f
        var boxVx = 0f
        var boxVy = 0f

        // Ground-plane decoupled 2x2 constant-velocity Kalman filters: [x, vx] and [y, vy]
        var hasGround = false
        var x = 0f
        var vx = 0f
        var px00 = 1f
        var px01 = 0f
        var px11 = 4f

        var y = 0f
        var vy = 0f
        var py00 = 1f
        var py01 = 0f
        var py11 = 9f

        var sigmaX = 0.5f
        var sigmaY = 1.0f
        var isBottomClipped = false
        var smoothedHeadingRad: Float? = null

        var firstHitNs = 0L
        var lastHitNs = 0L
        var hits = 0
        var ageFrames = 0
        var missedFrames = 0
    }

    private val slots = Array(MAX_TRACKS) { TrackSlot() }
    private val detProjections = arrayOfNulls<VisionGroundProjection>(MAX_DETS)
    private val costMatrix = FloatArray(MAX_TRACKS * MAX_DETS)
    private val slotMatched = BooleanArray(MAX_TRACKS)
    private val detMatched = BooleanArray(MAX_DETS)
    private val activeSnapshot = ArrayList<VisionTrackedObject>(MAX_TRACKS)

    private var lastTimestampNs = 0L
    private var nextTrackId = 1

    fun update(
        detections: List<VisionDetection>,
        ipm: PrecomputedIpmTransform,
        timestampNs: Long,
        projectionFn: (VisionDetection) -> VisionGroundProjection? = ipm::projectNormalizedBottomCenter
    ): List<VisionTrackedObject> {
        if (lastTimestampNs != 0L && (timestampNs - lastTimestampNs) > STALE_GAP_RESET_NS) {
            reset()
        }

        val dtSec = if (lastTimestampNs == 0L || timestampNs <= lastTimestampNs) {
            0f
        } else {
            ((timestampNs - lastTimestampNs) * 1e-9f).coerceIn(0.01f, 0.5f)
        }
        lastTimestampNs = timestampNs

        // 1. Predict all active tracks forward
        if (dtSec > 0f) {
            for (sIdx in 0 until MAX_TRACKS) {
                val slot = slots[sIdx]
                if (slot.active) {
                    predictSlot(slot, dtSec)
                }
            }
        }

        // 2. Project detections into metric ground coordinates once
        val detCount = min(detections.size, MAX_DETS)
        for (dIdx in 0 until detCount) {
            detProjections[dIdx] = projectionFn(detections[dIdx])
            detMatched[dIdx] = false
        }
        for (sIdx in 0 until MAX_TRACKS) {
            slotMatched[sIdx] = false
        }

        // 3. Populate cost matrix & solve greedy bipartite assignment
        for (sIdx in 0 until MAX_TRACKS) {
            val slot = slots[sIdx]
            val rowOffset = sIdx * MAX_DETS
            if (!slot.active) {
                for (dIdx in 0 until detCount) costMatrix[rowOffset + dIdx] = INVALID_COST
                continue
            }
            val slotFamily = classFamily(slot.label)
            val slotLeft = slot.cx - slot.w * 0.5f
            val slotTop = slot.cy - slot.h * 0.5f
            val slotRight = slot.cx + slot.w * 0.5f
            val slotBottom = slot.cy + slot.h * 0.5f

            for (dIdx in 0 until detCount) {
                val det = detections[dIdx]
                if (classFamily(det.label) != slotFamily) {
                    costMatrix[rowOffset + dIdx] = INVALID_COST
                    continue
                }
                val iou = computeIou(slotLeft, slotTop, slotRight, slotBottom, det.left, det.top, det.right, det.bottom)
                val proj = detProjections[dIdx]
                var d2Ground = MAX_GROUND_MAHAL_SQ + 1f
                var withinGroundGate = false
                if (slot.hasGround && proj != null) {
                    val dx = proj.xRadarM - slot.x
                    val dy = proj.yRadarM - slot.y
                    val sx2 = slot.px00 + proj.sigmaXM * proj.sigmaXM
                    val sy2 = slot.py00 + proj.sigmaYM * proj.sigmaYM
                    d2Ground = (dx * dx) / max(sx2, 0.04f) + (dy * dy) / max(sy2, 0.04f)
                    val maxDy = max(4.5f, 0.25f * slot.y)
                    withinGroundGate = d2Ground <= MAX_GROUND_MAHAL_SQ && abs(dx) <= 2.5f && abs(dy) <= maxDy
                }

                costMatrix[rowOffset + dIdx] = if (iou >= MIN_IOU_GATE || withinGroundGate) {
                    (1f - iou) + 0.15f * min(d2Ground, MAX_GROUND_MAHAL_SQ)
                } else {
                    INVALID_COST
                }
            }
        }

        while (true) {
            var bestCost = INVALID_COST
            var bestS = -1
            var bestD = -1
            for (sIdx in 0 until MAX_TRACKS) {
                if (!slots[sIdx].active || slotMatched[sIdx]) continue
                val rowOffset = sIdx * MAX_DETS
                for (dIdx in 0 until detCount) {
                    if (detMatched[dIdx]) continue
                    val c = costMatrix[rowOffset + dIdx]
                    if (c < bestCost) {
                        bestCost = c
                        bestS = sIdx
                        bestD = dIdx
                    }
                }
            }
            if (bestS < 0 || bestD < 0) break

            slotMatched[bestS] = true
            detMatched[bestD] = true
            updateMatchedSlot(slots[bestS], detections[bestD], detProjections[bestD], timestampNs, dtSec)
        }

        // 4. Coast or recycle unmatched slots
        for (sIdx in 0 until MAX_TRACKS) {
            val slot = slots[sIdx]
            if (!slot.active || slotMatched[sIdx]) continue

            val ageSinceHit = timestampNs - slot.lastHitNs
            if (slot.status == VisionTrackStatus.TENTATIVE || ageSinceHit > MAX_COAST_NS) {
                slot.active = false
            } else {
                slot.status = VisionTrackStatus.COASTING
                slot.missedFrames++
                slot.ageFrames++
                slot.confidence *= 0.90f
            }
        }

        // 5. Spawn new TENTATIVE slots for unmatched detections
        for (dIdx in 0 until detCount) {
            if (detMatched[dIdx]) continue
            initFreeSlot(detections[dIdx], detProjections[dIdx], timestampNs)
        }

        // 6. Build immutable painter-sorted snapshot
        activeSnapshot.clear()
        for (sIdx in 0 until MAX_TRACKS) {
            val slot = slots[sIdx]
            if (!slot.active) continue

            val halfW = slot.w * 0.5f
            val halfH = slot.h * 0.5f
            val speed = if (slot.hasGround) hypot(slot.vx, slot.vy) else 0f
            val range = if (slot.hasGround) hypot(slot.x, slot.y) else 0f
            val ttc = if (slot.hasGround && slot.vy < -0.3f && slot.y > 0.5f) {
                (slot.y / -slot.vy).coerceAtMost(99.9f)
            } else {
                Float.POSITIVE_INFINITY
            }

            activeSnapshot.add(
                VisionTrackedObject(
                    trackId = slot.trackId,
                    classId = slot.classId,
                    label = slot.label,
                    confidence = slot.confidence,
                    status = slot.status,
                    left = (slot.cx - halfW).coerceIn(0f, 1f),
                    top = (slot.cy - halfH).coerceIn(0f, 1f),
                    right = (slot.cx + halfW).coerceIn(0f, 1f),
                    bottom = (slot.cy + halfH).coerceIn(0f, 1f),
                    boxVxNormPerSec = slot.boxVx,
                    boxVyNormPerSec = slot.boxVy,
                    hasGroundProjection = slot.hasGround,
                    xM = slot.x,
                    yM = slot.y,
                    vxMps = slot.vx,
                    vyMps = slot.vy,
                    speedMps = speed,
                    headingRad = slot.smoothedHeadingRad,
                    rangeM = range,
                    sigmaXM = slot.sigmaX,
                    sigmaYM = slot.sigmaY,
                    ttcSec = ttc,
                    isBottomClipped = slot.isBottomClipped,
                    ageFrames = slot.ageFrames,
                    missedFrames = slot.missedFrames
                )
            )
        }
        activeSnapshot.sortByDescending { if (it.hasGroundProjection) it.yM else 0f }
        return activeSnapshot.toList()
    }

    fun reset() {
        for (slot in slots) {
            slot.active = false
            slot.hasGround = false
            slot.smoothedHeadingRad = null
        }
        lastTimestampNs = 0L
        nextTrackId = 1
    }

    private fun predictSlot(slot: TrackSlot, dt: Float) {
        slot.cx = (slot.cx + slot.boxVx * dt).coerceIn(0f, 1f)
        slot.cy = (slot.cy + slot.boxVy * dt).coerceIn(0f, 1f)

        if (!slot.hasGround) return

        val dt2 = dt * dt
        val dt3 = dt2 * dt * 0.5f
        val dt4 = dt2 * dt2 * 0.25f

        // Predict [x, vx] with F = [[1, dt], [0, 1]] and Q = qx * [[dt4, dt3], [dt3, dt2]]
        slot.x += slot.vx * dt
        val p00x = slot.px00 + dt * (slot.px01 + slot.px01 + dt * slot.px11) + processNoiseX * dt4
        val p01x = slot.px01 + dt * slot.px11 + processNoiseX * dt3
        val p11x = slot.px11 + processNoiseX * dt2
        slot.px00 = p00x
        slot.px01 = p01x
        slot.px11 = p11x

        // Predict [y, vy]
        slot.y = (slot.y + slot.vy * dt).coerceAtLeast(0.5f)
        val p00y = slot.py00 + dt * (slot.py01 + slot.py01 + dt * slot.py11) + processNoiseY * dt4
        val p01y = slot.py01 + dt * slot.py11 + processNoiseY * dt3
        val p11y = slot.py11 + processNoiseY * dt2
        slot.py00 = p00y
        slot.py01 = p01y
        slot.py11 = p11y
    }

    private fun updateMatchedSlot(
        slot: TrackSlot,
        det: VisionDetection,
        proj: VisionGroundProjection?,
        timestampNs: Long,
        dtSec: Float
    ) {
        val detCx = (det.left + det.right) * 0.5f
        val detCy = (det.top + det.bottom) * 0.5f
        val detW = (det.right - det.left).coerceAtLeast(0.005f)
        val detH = (det.bottom - det.top).coerceAtLeast(0.005f)

        val prevCx = slot.cx
        val prevCy = slot.cy
        slot.cx += BOX_SMOOTH_ALPHA * (detCx - slot.cx)
        slot.cy += BOX_SMOOTH_ALPHA * (detCy - slot.cy)
        slot.w += BOX_SMOOTH_ALPHA * (detW - slot.w)
        slot.h += BOX_SMOOTH_ALPHA * (detH - slot.h)

        if (dtSec > 0.01f) {
            val instVx = ((slot.cx - prevCx) / dtSec).coerceIn(-1.5f, 1.5f)
            val instVy = ((slot.cy - prevCy) / dtSec).coerceIn(-1.5f, 1.5f)
            slot.boxVx = 0.6f * slot.boxVx + 0.4f * instVx
            slot.boxVy = 0.6f * slot.boxVy + 0.4f * instVy
        }

        slot.classId = det.classId
        slot.label = det.label
        slot.confidence = det.confidence
        slot.missedFrames = 0
        slot.ageFrames++
        slot.lastHitNs = timestampNs

        if (slot.status == VisionTrackStatus.TENTATIVE) {
            if ((timestampNs - slot.firstHitNs) > CONFIRM_WINDOW_NS) {
                slot.firstHitNs = timestampNs
                slot.hits = 1
            } else {
                slot.hits++
                if (slot.hits >= CONFIRM_MIN_HITS) {
                    slot.status = VisionTrackStatus.CONFIRMED
                }
            }
        } else {
            slot.hits++
            slot.status = VisionTrackStatus.CONFIRMED
        }

        if (proj != null) {
            if (!slot.hasGround) {
                initGroundState(slot, proj)
            } else {
                // Scalar 2x2 Kalman measurement update on [x, vx]
                val rx = proj.sigmaXM * proj.sigmaXM
                val sx = slot.px00 + rx
                val kx0 = slot.px00 / sx
                val kx1 = slot.px01 / sx
                val innovX = proj.xRadarM - slot.x
                slot.x += kx0 * innovX
                slot.vx += kx1 * innovX
                val nextPx00 = (1f - kx0) * slot.px00
                val nextPx01 = (1f - kx0) * slot.px01
                val nextPx11 = slot.px11 - kx1 * slot.px01
                slot.px00 = nextPx00.coerceAtLeast(1e-4f)
                slot.px01 = nextPx01
                slot.px11 = nextPx11.coerceAtLeast(1e-3f)

                // Scalar 2x2 Kalman measurement update on [y, vy]
                val ry = proj.sigmaYM * proj.sigmaYM
                val sy = slot.py00 + ry
                val ky0 = slot.py00 / sy
                val ky1 = slot.py01 / sy
                val innovY = proj.yRadarM - slot.y
                slot.y = (slot.y + ky0 * innovY).coerceAtLeast(0.5f)
                slot.vy += ky1 * innovY
                val nextPy00 = (1f - ky0) * slot.py00
                val nextPy01 = (1f - ky0) * slot.py01
                val nextPy11 = slot.py11 - ky1 * slot.py01
                slot.py00 = nextPy00.coerceAtLeast(1e-4f)
                slot.py01 = nextPy01
                slot.py11 = nextPy11.coerceAtLeast(1e-3f)

                slot.sigmaX = proj.sigmaXM
                slot.sigmaY = proj.sigmaYM
                slot.isBottomClipped = proj.isBottomClipped

                val speed = hypot(slot.vx, slot.vy)
                if (speed >= MOVING_SPEED_MPS) {
                    val rawYaw = atan2(slot.vx, slot.vy)
                    val prev = slot.smoothedHeadingRad
                    slot.smoothedHeadingRad = if (prev == null) {
                        rawYaw
                    } else {
                        val diff = ((rawYaw - prev + PI.toFloat()) % TWO_PI + TWO_PI) % TWO_PI - PI.toFloat()
                        val nextYaw = prev + HEADING_EMA_ALPHA * diff
                        ((nextYaw + PI.toFloat()) % TWO_PI + TWO_PI) % TWO_PI - PI.toFloat()
                    }
                } else {
                    slot.smoothedHeadingRad = null
                }
            }
        }
    }

    private fun initFreeSlot(det: VisionDetection, proj: VisionGroundProjection?, timestampNs: Long) {
        val slot = slots.firstOrNull { !it.active } ?: return
        slot.active = true
        slot.trackId = nextTrackId++
        slot.classId = det.classId
        slot.label = det.label
        slot.confidence = det.confidence
        slot.status = VisionTrackStatus.TENTATIVE

        slot.cx = (det.left + det.right) * 0.5f
        slot.cy = (det.top + det.bottom) * 0.5f
        slot.w = (det.right - det.left).coerceAtLeast(0.005f)
        slot.h = (det.bottom - det.top).coerceAtLeast(0.005f)
        slot.boxVx = 0f
        slot.boxVy = 0f

        slot.firstHitNs = timestampNs
        slot.lastHitNs = timestampNs
        slot.hits = 1
        slot.ageFrames = 1
        slot.missedFrames = 0
        slot.smoothedHeadingRad = null

        if (proj != null) {
            initGroundState(slot, proj)
        } else {
            slot.hasGround = false
            slot.x = 0f
            slot.vx = 0f
            slot.y = 0f
            slot.vy = 0f
        }
    }

    private fun initGroundState(slot: TrackSlot, proj: VisionGroundProjection) {
        slot.hasGround = true
        slot.x = proj.xRadarM
        slot.vx = 0f
        slot.px00 = proj.sigmaXM * proj.sigmaXM
        slot.px01 = 0f
        slot.px11 = 9.0f

        slot.y = proj.yRadarM
        slot.vy = 0f
        slot.py00 = proj.sigmaYM * proj.sigmaYM
        slot.py01 = 0f
        slot.py11 = 25.0f

        slot.sigmaX = proj.sigmaXM
        slot.sigmaY = proj.sigmaYM
        slot.isBottomClipped = proj.isBottomClipped
    }

    private fun classFamily(label: String): Int = when (label.lowercase()) {
        "car", "truck", "bus" -> 1
        "motorcycle", "bicycle" -> 2
        "person" -> 3
        else -> 4
    }

    private fun computeIou(
        l1: Float, t1: Float, r1: Float, b1: Float,
        l2: Float, t2: Float, r2: Float, b2: Float
    ): Float {
        val ix1 = max(l1, l2)
        val iy1 = max(t1, t2)
        val ix2 = min(r1, r2)
        val iy2 = min(b1, b2)
        if (ix2 <= ix1 || iy2 <= iy1) return 0f
        val inter = (ix2 - ix1) * (iy2 - iy1)
        val a1 = max(0f, r1 - l1) * max(0f, b1 - t1)
        val a2 = max(0f, r2 - l2) * max(0f, b2 - t2)
        val union = a1 + a2 - inter
        return if (union > 1e-6f) inter / union else 0f
    }
}
