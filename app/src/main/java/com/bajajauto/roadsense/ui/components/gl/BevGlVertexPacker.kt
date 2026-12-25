package com.bajajauto.roadsense.ui.components.gl

import com.bajajauto.roadsense.fusion.model.FusedFcwLevel
import com.bajajauto.roadsense.fusion.model.FusedSceneSnapshot
import com.bajajauto.roadsense.fusion.model.FusionDisplayMode
import com.bajajauto.roadsense.fusion.model.FusionTrackStatus
import com.bajajauto.roadsense.models.RadarFrame
import com.bajajauto.roadsense.perception.CustomPerceptionSnapshot
import com.bajajauto.roadsense.perception.TrackerSourceMode
import com.bajajauto.roadsense.vision.tracking.VisionTrackStatus
import com.bajajauto.roadsense.vision.tracking.VisionTrackedObject
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * Foxglove-inspired dynamic native buffer packer (`DynamicBufferGeometry` pattern) for OpenGL ES 3.0.
 *
 * Supports both:
 * - **2D Orthographic BEV** (Doppler point coloring, concentric SDF rings, pixel-exact Skia parity, optional zoom/pan & trails), and
 * - **3D Perspective Orbit BEV** (longitudinal-distance point coloring, 3D elevation `pt.z`, extruded 3D ego silhouette,
 *   oriented 3D EKF track bounding boxes, 3D velocity arrows, and screen-projected billboard labels).
 *
 * Pre-allocates direct `ByteBuffer` / `FloatBuffer` pools with `1.5×` growth slack so steady-state
 * 20–60 Hz frames incur **0 heap allocations** and **0 GC pauses**.
 */
class BevGlVertexPacker(
    initialPointCapacity: Int = 1024,
    initialClusterCapacity: Int = 128,
    initialRingCapacity: Int = 128,
    initialSolidVertexCapacity: Int = 1024,
    initialLineVertexCapacity: Int = 512,
    initialTextGlyphCapacity: Int = 256
) {
    companion object {
        // Interleaved float strides
        const val POINT_FLOATS = 5        // x, y, z, colorIdOrNormY, alpha
        const val RING_FLOATS = 4         // sx, sy, outerExtentPx, styleId
        const val SOLID_VERTEX_FLOATS = 7 // x, y, z, r, g, b, a
        const val LINE_VERTEX_FLOATS = 7  // x, y, z, r, g, b, a
        const val GRID3D_FLOATS = 2       // worldX, worldY (z = 0)
        const val TEXT_VERTEX_FLOATS = 8  // sx, sy, u, v, r, g, b, a
        const val VERTS_PER_GLYPH = 6

        const val COLOR_ID_APPR = 0f
        const val COLOR_ID_REC = 1f
        const val COLOR_ID_STAT = 2f

        const val STYLE_TRACK_CLUTTER = -6f
        const val STYLE_TRACK_PASSIVE_STAT = -5f
        const val STYLE_TRACK_PASSIVE = -4f
        const val STYLE_TRACK_FUSED = -3f
        const val STYLE_TRACK_STATIONARY = -2f
        const val STYLE_CLUSTER = -1f
        const val STYLE_TRACK_DEFAULT = 0f
        const val STYLE_TRACK_ACC = 1f
        const val STYLE_TRACK_FCW = 2f
        const val STYLE_FCW_FALLBACK = 3f

        const val DOPPLER_STATIONARY_THRESH = 0.35f
        const val MIN_SNR_DB = 15f
        const val MAX_TRAIL_FRAMES = 20

        private const val HEX_SEGMENTS = 6
        private val HEX_COS = FloatArray(HEX_SEGMENTS + 1) { i -> cos(2.0 * PI * i / HEX_SEGMENTS).toFloat() }
        private val HEX_SIN = FloatArray(HEX_SEGMENTS + 1) { i -> sin(2.0 * PI * i / HEX_SEGMENTS).toFloat() }
    }

    private class GrowableFloatPool(initialFloats: Int) {
        var byteBuffer: ByteBuffer = allocateDirectFloats(initialFloats)
            private set
        var floatBuffer: FloatBuffer = byteBuffer.asFloatBuffer()
            private set
        var capacityFloats: Int = initialFloats
            private set
        var floatCount: Int = 0
            private set
        var backingArray: FloatArray = FloatArray(initialFloats)
            private set

        fun clear() {
            floatCount = 0
        }

        fun ensureAdditional(extraFloats: Int) {
            val required = floatCount + extraFloats
            if (required <= capacityFloats) return
            val grown = maxOf(required, (capacityFloats * 3) / 2)
            backingArray = backingArray.copyOf(grown)
            byteBuffer = allocateDirectFloats(grown)
            floatBuffer = byteBuffer.asFloatBuffer()
            capacityFloats = grown
        }

        fun put2(a: Float, b: Float) {
            ensureAdditional(2)
            val arr = backingArray
            var i = floatCount
            arr[i++] = a; arr[i++] = b
            floatCount = i
        }

        fun put4(a: Float, b: Float, c: Float, d: Float) {
            ensureAdditional(4)
            val arr = backingArray
            var i = floatCount
            arr[i++] = a; arr[i++] = b; arr[i++] = c; arr[i++] = d
            floatCount = i
        }

        fun put5(a: Float, b: Float, c: Float, d: Float, e: Float) {
            ensureAdditional(5)
            val arr = backingArray
            var i = floatCount
            arr[i++] = a; arr[i++] = b; arr[i++] = c; arr[i++] = d; arr[i++] = e
            floatCount = i
        }

        fun put7(a: Float, b: Float, c: Float, d: Float, e: Float, f: Float, g: Float) {
            ensureAdditional(7)
            val arr = backingArray
            var i = floatCount
            arr[i++] = a; arr[i++] = b; arr[i++] = c; arr[i++] = d; arr[i++] = e; arr[i++] = f; arr[i++] = g
            floatCount = i
        }

        fun put8(a: Float, b: Float, c: Float, d: Float, e: Float, f: Float, g: Float, h: Float) {
            ensureAdditional(8)
            val arr = backingArray
            var i = floatCount
            arr[i++] = a; arr[i++] = b; arr[i++] = c; arr[i++] = d
            arr[i++] = e; arr[i++] = f; arr[i++] = g; arr[i++] = h
            floatCount = i
        }

        fun commitToDirectBuffer(): FloatBuffer {
            floatBuffer.clear()
            if (floatCount > 0) {
                floatBuffer.put(backingArray, 0, floatCount)
            }
            floatBuffer.flip()
            return floatBuffer
        }

        private fun allocateDirectFloats(count: Int): ByteBuffer =
            ByteBuffer.allocateDirect(count * 4).order(ByteOrder.nativeOrder())
    }

    private val pointsPool = GrowableFloatPool(initialPointCapacity * POINT_FLOATS)
    private val ringsPool = GrowableFloatPool((initialClusterCapacity + initialRingCapacity) * RING_FLOATS)
    private val solidPool = GrowableFloatPool(initialSolidVertexCapacity * SOLID_VERTEX_FLOATS)
    private val linesPool = GrowableFloatPool(initialLineVertexCapacity * LINE_VERTEX_FLOATS)
    private val grid3dPool = GrowableFloatPool(6 * GRID3D_FLOATS)
    private val textPool = GrowableFloatPool(initialTextGlyphCapacity * VERTS_PER_GLYPH * TEXT_VERTEX_FLOATS)

    // Reusable scratch buffers (0 heap allocs per frame)
    private val labelSb = StringBuilder(64)
    private val projXY = FloatArray(2)
    private val scratchStixelRgb = FloatArray(3)

    // Adaptive SNR normalization window across visible points (supports SNR outside 5..35 dB)
    var currentSnrMinDb: Float = BevPanelColorizer.DEFAULT_SNR_MIN_DB
        private set
    var currentSnrMaxDb: Float = BevPanelColorizer.DEFAULT_SNR_MAX_DB
        private set
    private var hasSnrBounds = false

    // Lightweight ring buffer of recent frames for configurable decay persistence (up to 1.0s @ 20Hz)
    private val trailFrames = arrayOfNulls<RadarFrame>(MAX_TRAIL_FRAMES)
    private var trailCount = 0
    private var lastTrailSeq = Long.MIN_VALUE

    var pointCount: Int = 0
        private set
    var clusterRingCount: Int = 0
        private set
    var trackRingCount: Int = 0
        private set
    var totalRingCount: Int = 0
        private set
    var solidVertexCount: Int = 0
        private set
    var lineVertexCount: Int = 0
        private set
    var grid3dVertexCount: Int = 0
        private set
    var textVertexCount: Int = 0
        private set

    fun pointsBuffer(): FloatBuffer = pointsPool.floatBuffer
    fun pointsByteSize(): Int = pointsPool.floatCount * 4
    fun pointsCapacityBytes(): Int = pointsPool.capacityFloats * 4
    internal fun pointsBackingArray(): FloatArray = pointsPool.backingArray

    fun ringsBuffer(): FloatBuffer = ringsPool.floatBuffer
    fun ringsByteSize(): Int = ringsPool.floatCount * 4
    fun ringsCapacityBytes(): Int = ringsPool.capacityFloats * 4
    internal fun ringsBackingArray(): FloatArray = ringsPool.backingArray

    fun solidBuffer(): FloatBuffer = solidPool.floatBuffer
    fun solidByteSize(): Int = solidPool.floatCount * 4
    fun solidCapacityBytes(): Int = solidPool.capacityFloats * 4
    internal fun solidBackingArray(): FloatArray = solidPool.backingArray

    fun linesBuffer(): FloatBuffer = linesPool.floatBuffer
    fun linesByteSize(): Int = linesPool.floatCount * 4
    fun linesCapacityBytes(): Int = linesPool.capacityFloats * 4
    internal fun linesBackingArray(): FloatArray = linesPool.backingArray

    fun grid3dBuffer(): FloatBuffer = grid3dPool.floatBuffer
    fun grid3dByteSize(): Int = grid3dPool.floatCount * 4
    fun grid3dCapacityBytes(): Int = grid3dPool.capacityFloats * 4

    fun textBuffer(): FloatBuffer = textPool.floatBuffer
    fun textByteSize(): Int = textPool.floatCount * 4
    fun textCapacityBytes(): Int = textPool.capacityFloats * 4
    internal fun textBackingArray(): FloatArray = textPool.backingArray

    fun clearTrail() {
        for (i in 0 until MAX_TRAIL_FRAMES) trailFrames[i] = null
        trailCount = 0
        lastTrailSeq = Long.MIN_VALUE
    }

    private fun recordTrailFrame(frame: RadarFrame?, decayFrameCount: Int) {
        if (decayFrameCount <= 1 || frame == null) {
            clearTrail()
            return
        }
        val seq = frame.header.frameNumber
        if (seq == lastTrailSeq && trailCount > 0) return
        lastTrailSeq = seq
        if (trailCount < MAX_TRAIL_FRAMES) {
            trailFrames[trailCount++] = frame
        } else {
            for (i in 0 until MAX_TRAIL_FRAMES - 1) {
                trailFrames[i] = trailFrames[i + 1]
            }
            trailFrames[MAX_TRAIL_FRAMES - 1] = frame
        }
    }

    private fun computeTrailAlpha(slotIndex: Int, totalSlots: Int): Float {
        if (totalSlots <= 1) return 1.0f
        val t = (slotIndex + 1).toFloat() / totalSlots.toFloat()
        return 0.16f + 0.84f * t * t
    }

    private fun updateSmartSnrBoundsForFrames(
        frame: RadarFrame,
        decayFrameCount: Int,
        dynamicOnly: Boolean,
        minSnrFilter: Boolean,
        hideOutliers: Boolean
    ) {
        var obsMin = Float.POSITIVE_INFINITY
        var obsMax = Float.NEGATIVE_INFINITY
        var any = false

        fun scanFrame(f: RadarFrame) {
            val pts = f.points
            for (i in pts.indices) {
                val pt = pts[i]
                if (!pt.snrDb.isFinite()) continue
                if ((!dynamicOnly || abs(pt.doppler) > DOPPLER_STATIONARY_THRESH) &&
                    (!minSnrFilter || pt.snrDb >= MIN_SNR_DB) &&
                    (!hideOutliers || !pt.isOutlier)
                ) {
                    if (pt.snrDb < obsMin) obsMin = pt.snrDb
                    if (pt.snrDb > obsMax) obsMax = pt.snrDb
                    any = true
                }
            }
        }

        if (decayFrameCount > 1 && trailCount > 0) {
            val renderCount = minOf(decayFrameCount, trailCount)
            val startIdx = trailCount - renderCount
            for (tIdx in startIdx until trailCount) {
                val tf = trailFrames[tIdx] ?: continue
                scanFrame(tf)
            }
        } else {
            scanFrame(frame)
        }

        if (any) {
            val (nextMin, nextMax) = BevPanelColorizer.computeSmartSnrBounds(
                observedMinDb = obsMin,
                observedMaxDb = obsMax,
                prevMinDb = currentSnrMinDb,
                prevMaxDb = currentSnrMaxDb,
                hasPrev = hasSnrBounds
            )
            currentSnrMinDb = nextMin
            currentSnrMaxDb = nextMax
            hasSnrBounds = true
        }
    }

    /**
     * Packs a 2D Orthographic BEV frame into direct native buffers ready for OpenGL ES 3.0 upload.
     */
    fun packFrame(
        frame: RadarFrame?,
        metrics: BevViewportMetrics,
        atlas: BevGlyphAtlasMetrics,
        dynamicOnly: Boolean,
        minSnrFilter: Boolean,
        showGrid: Boolean,
        showClusters: Boolean,
        showRawPoints: Boolean,
        showTracks: Boolean,
        trailEnabled: Boolean = false,
        decayFrameCount: Int = if (trailEnabled) 4 else 1,
        colorMode: BevPointColorMode = BevPointColorMode.AUTO,
        colorMap: BevColorMap = BevColorMap.TURBO,
        hideOutliers: Boolean = false,
        showRoadLanes: Boolean = false,
        flipZ: Boolean = false,
        visionTracks: List<VisionTrackedObject> = emptyList(),
        confirmedTracksOnly: Boolean = false,
        fusedScene: FusedSceneSnapshot? = null,
        fusionDisplayMode: FusionDisplayMode = FusionDisplayMode.RAW_RADAR,
        trackerSourceMode: TrackerSourceMode = TrackerSourceMode.ONBOARD,
        showDogmaGrid: Boolean = false,
        showSceneStructures: Boolean = false,
        customPerception: CustomPerceptionSnapshot? = null
    ) {
        resetCounts()
        val effectiveDecayFrames = decayFrameCount.coerceIn(1, MAX_TRAIL_FRAMES)
        recordTrailFrame(frame, effectiveDecayFrames)
        val isFusionLinked = fusionDisplayMode.isFusionActive && fusedScene?.isVisionLinked == true

        if (!metrics.isValid) {
            commitAll()
            return
        }

        val originX = metrics.originX
        val originY = metrics.originY
        val scale = metrics.scalePxPerMeter
        val w = metrics.widthPx
        val h = metrics.heightPx
        val maxRangeMeters = metrics.maxRangeMeters
        val resolvedColorMode = colorMode.resolveForView(is3d = false)

        // 0. Road Lanes & TLV 4 Road Boundaries (2D linesPool rendered below ego & targets)
        if (showRoadLanes) {
            packRoadLanes2D(frame, originX, originY, scale, maxRangeMeters)
        }

        // 1. Ego vehicle triangle (first 3 vertices of solidPool, #00E5FF)
        val egoW = 24f
        val egoH = 32f
        pushTriangle2D(
            originX, originY - egoH,
            originX + egoW * 0.5f, originY,
            originX - egoW * 0.5f, originY,
            0.0f, 0.898f, 1.0f, 1.0f
        )

        // 2. Range ring labels (when grid is enabled)
        if (showGrid) {
            var ringDist = metrics.ringStepMeters
            var rCount = 0
            while (ringDist <= metrics.maxVisibleDistMeters && rCount < 16) {
                val labelY = originY - ringDist * scale + 28f
                if (labelY in 8f..(h - 4f)) {
                    labelSb.setLength(0)
                    labelSb.append(ringDist.toInt()).append('m')
                    pushCenteredText(
                        text = labelSb,
                        centerX = originX,
                        baselineY = labelY,
                        textSizePx = 28f,
                        atlas = atlas,
                        r = 176f / 255f, g = 190f / 255f, b = 197f / 255f, a = 160f / 255f
                    )
                }
                rCount++
                ringDist += metrics.ringStepMeters
            }
        }

        // 3. Clusters (TLV Type 2)
        if (showClusters && frame != null) {
            val clusters = frame.clusters
            for (i in clusters.indices) {
                val c = clusters[i]
                val cx = originX + c.x * scale
                val cy = originY - c.y * scale
                if (cy in 0f..originY && cx in 0f..w) {
                    ringsPool.put4(cx, cy, 18.0f, STYLE_CLUSTER)
                    clusterRingCount++
                }
            }
        }

        // 4. Point Cloud Reflections (TLV Type 1, Foxglove color scheme + optional up to 1.0s decay)
        if (showRawPoints && frame != null) {
            if (resolvedColorMode == BevPointColorMode.SNR) {
                updateSmartSnrBoundsForFrames(frame, effectiveDecayFrames, dynamicOnly, minSnrFilter, hideOutliers)
            }
            if (effectiveDecayFrames > 1 && trailCount > 0) {
                val renderCount = minOf(effectiveDecayFrames, trailCount)
                val startIdx = trailCount - renderCount
                for (tIdx in startIdx until trailCount) {
                    val tf = trailFrames[tIdx] ?: continue
                    val alpha = computeTrailAlpha(tIdx - startIdx, renderCount)
                    packPoints2D(
                        frame = tf,
                        originX = originX,
                        originY = originY,
                        scale = scale,
                        w = w,
                        maxRangeMeters = maxRangeMeters,
                        dynamicOnly = dynamicOnly,
                        minSnrFilter = minSnrFilter,
                        hideOutliers = hideOutliers,
                        resolvedColorMode = resolvedColorMode,
                        flipZ = flipZ,
                        alpha = alpha
                    )
                }
            } else {
                packPoints2D(
                    frame = frame,
                    originX = originX,
                    originY = originY,
                    scale = scale,
                    w = w,
                    maxRangeMeters = maxRangeMeters,
                    dynamicOnly = dynamicOnly,
                    minSnrFilter = minSnrFilter,
                    hideOutliers = hideOutliers,
                    resolvedColorMode = resolvedColorMode,
                    flipZ = flipZ,
                    alpha = 1.0f
                )
            }
        }

        // 5. Tracked Targets (TLV Type 3) + ADAS FCW/ACC highlighting (TLV Type 6)
        if (showTracks && frame != null && trackerSourceMode != TrackerSourceMode.CUSTOM) {
            val packedMatch = BevTrackAssociator.matchPacked(frame, confirmedTracksOnly)
            val matchedFcwIndex = BevTrackAssociator.unpackFcwIndex(packedMatch)
            val matchedAccIndex = BevTrackAssociator.unpackAccIndex(packedMatch)
            val fcwAlert = frame.canOutputs?.fcw
            val tracks = frame.tracks

            for (idx in tracks.indices) {
                val track = tracks[idx]
                if (confirmedTracksOnly && !track.isConfirmedOrCoasted) continue
                val fusedTrack = if (isFusionLinked) fusedScene?.radarStatusByTid?.get(track.tid) else null
                val fStatus = fusedTrack?.status
                if (isFusionLinked &&
                    fusionDisplayMode == FusionDisplayMode.FUSED_CLEAN &&
                    fStatus == FusionTrackStatus.RADAR_CLUTTER_SUPPRESSED
                ) {
                    continue
                }
                val tx = originX + track.x * scale
                val ty = originY - track.y * scale
                if (ty in 0f..originY && tx in 0f..w) {
                    val isFcw = idx == matchedFcwIndex
                    val isAcc = idx == matchedAccIndex
                    val isFused = isFusionLinked && fStatus == FusionTrackStatus.CONFIRMED_FUSED
                    val isClutter = isFusionLinked && fStatus == FusionTrackStatus.RADAR_CLUTTER_SUPPRESSED
                    val isPassiveDim = isFusionLinked && fStatus == FusionTrackStatus.RADAR_ONLY_PASSIVE
                    val trackRadius = if (isFcw || isAcc || isFused) 16f else 14f
                    val outerExtent = when {
                        isFcw -> trackRadius + 5f
                        isAcc -> trackRadius + 4.5f
                        isFused -> trackRadius + 4.0f
                        else -> trackRadius + 2f
                    }
                    val style = when {
                        isFcw -> STYLE_TRACK_FCW
                        isAcc -> STYLE_TRACK_ACC
                        isFused -> STYLE_TRACK_FUSED
                        isClutter -> STYLE_TRACK_CLUTTER
                        isPassiveDim && track.isStationary -> STYLE_TRACK_PASSIVE_STAT
                        isPassiveDim -> STYLE_TRACK_PASSIVE
                        track.isStationary -> STYLE_TRACK_STATIONARY
                        else -> STYLE_TRACK_DEFAULT
                    }
                    ringsPool.put4(tx, ty, outerExtent, style)
                    trackRingCount++

                    val vxPx = track.vx * scale * 0.75f
                    val vyPx = -track.vy * scale * 0.75f
                    val vSpeed = hypot(vxPx, vyPx)
                    if (vSpeed > 0.8f) {
                        val vr: Float
                        val vg: Float
                        val vb: Float
                        val va: Float
                        when {
                            isFcw -> { vr = 1.0f; vg = 0x52 / 255f; vb = 0x52 / 255f; va = 1.0f }
                            isAcc -> { vr = 0x80 / 255f; vg = 0xD8 / 255f; vb = 1.0f; va = 1.0f }
                            isFused -> { vr = 0.0f; vg = 0.902f; vb = 0.463f; va = 1.0f }
                            isClutter -> { vr = 0.471f; vg = 0.565f; vb = 0.612f; va = 0.22f }
                            track.isStationary -> {
                                vr = 0.506f; vg = 0.780f; vb = 0.518f
                                va = if (isPassiveDim) 0.42f else 1.0f
                            }
                            else -> {
                                vr = 1.0f; vg = 0xD5 / 255f; vb = 0x4F / 255f
                                va = if (isPassiveDim) 0.42f else 1.0f
                            }
                        }
                        val theta = atan2(vyPx, vxPx)
                        val ux = cos(theta)
                        val uy = sin(theta)
                        val px = -uy
                        val py = ux

                        val circX = tx + ux * trackRadius
                        val circY = ty + uy * trackRadius
                        val triLen = 6.5f
                        val triWidth = 4f
                        val tipX = circX + ux * triLen
                        val tipY = circY + uy * triLen
                        val b1X = circX - ux * 2f + px * triWidth
                        val b1Y = circY - uy * 2f + py * triWidth
                        val b2X = circX - ux * 2f - px * triWidth
                        val b2Y = circY - uy * 2f - py * triWidth
                        pushTriangle2D(tipX, tipY, b1X, b1Y, b2X, b2Y, vr, vg, vb, va)

                        if (vSpeed > trackRadius) {
                            val endX = tx + vxPx
                            val endY = ty + vyPx
                            pushThickSegment2D(tipX, tipY, endX, endY, 1.0f, vr, vg, vb, va)
                            pushDisc2D(endX, endY, 3.0f, vr, vg, vb, va)
                        }
                    }

                    appendTrackLabel(
                        tid = track.tid,
                        isFcw = isFcw,
                        isAcc = isAcc,
                        isStationary = track.isStationary,
                        centerX = tx,
                        baselineY = ty - trackRadius - 6f,
                        atlas = atlas,
                        isFusionLinked = isFusionLinked,
                        fusionStatus = fStatus,
                        semanticTag = fusedTrack?.shortClassTag
                    )
                }
            }

            // Fallback FCW target
            val suppressFcwBanner = isFusionLinked &&
                fusionDisplayMode == FusionDisplayMode.FUSED_CLEAN &&
                fusedScene?.fcwDecision?.level == FusedFcwLevel.SUPPRESSED_CLUTTER_ALERT
            if (!suppressFcwBanner && fcwAlert != null && fcwAlert.stage > 0 && matchedFcwIndex < 0 && fcwAlert.targetY > 0.5f) {
                val ftx = originX + fcwAlert.targetX * scale
                val fty = originY - fcwAlert.targetY * scale
                if (fty in 0f..originY && ftx in 0f..w) {
                    val fRadius = 16f
                    ringsPool.put4(ftx, fty, fRadius + 8f, STYLE_FCW_FALLBACK)
                    trackRingCount++

                    labelSb.setLength(0)
                    labelSb.append("[FCW S").append(fcwAlert.stage).append(']')
                    pushCenteredText(
                        text = labelSb,
                        centerX = ftx,
                        baselineY = fty - fRadius - 6f,
                        textSizePx = 24f,
                        atlas = atlas,
                        r = 1.0f, g = 82f / 255f, b = 82f / 255f, a = 1.0f
                    )
                }
            }

            if (!suppressFcwBanner && fcwAlert != null && fcwAlert.stage > 0) {
                pushFcwBanner(fcwAlert.stage, fcwAlert.ttcSec, fcwAlert.targetY, metrics.widthPx * 0.5f, atlas)
            }
        }

        packVisionTracks2D(visionTracks, originX, originY, scale, metrics.widthPx, fusedScene, isFusionLinked)

        if (showDogmaGrid && customPerception != null) {
            packCustomDogma2D(customPerception, originX, originY, scale, w, maxRangeMeters)
        }
        if (showSceneStructures && customPerception != null) {
            packCustomStructures(customPerception, is3D = false, originX = originX, originY = originY, scale = scale, maxRangeMeters = maxRangeMeters)
        }
        if (showTracks && trackerSourceMode.needsCustomEngine && customPerception != null) {
            packCustomTracks2D(customPerception, originX, originY, scale, w, atlas, confirmedTracksOnly)
        }

        finalizeCountsAndCommit()
    }

    /**
     * Packs a 3D Perspective Orbit BEV frame in ISO radar world coordinates (`+X` right, `+Y` forward, `+Z` up):
     * - Point cloud colored by **longitudinal distance** (`clamp(pt.y / maxRangeMeters, 0..1)`),
     * - 3D ground plane quad (`z = 0`) for analytical range arcs, FOV rays & Cartesian grid,
     * - 3D extruded ego vehicle chevron + wireframe,
     * - 3D oriented EKF track bounding boxes (translucent ground footprint + 12-edge wireframe + 3D velocity arrow),
     * - Screen-projected billboard range & `#TID [FCW/ACC]` labels + FCW warning banner.
     */
    fun packFrame3D(
        frame: RadarFrame?,
        widthPx: Float,
        heightPx: Float,
        maxRangeMeters: Float,
        mvp3d16: FloatArray,
        atlas: BevGlyphAtlasMetrics,
        dynamicOnly: Boolean,
        minSnrFilter: Boolean,
        showGrid: Boolean,
        showClusters: Boolean,
        showRawPoints: Boolean,
        showTracks: Boolean,
        trailEnabled: Boolean = false,
        decayFrameCount: Int = if (trailEnabled) 4 else 1,
        colorMode: BevPointColorMode = BevPointColorMode.AUTO,
        colorMap: BevColorMap = BevColorMap.TURBO,
        stixelsEnabled: Boolean = true,
        hideOutliers: Boolean = false,
        showRoadLanes: Boolean = true,
        flipZ: Boolean = false,
        visionTracks: List<VisionTrackedObject> = emptyList(),
        visionRelCamSin: Float = 0f,
        visionRelCamCos: Float = 1f,
        trackOrientationMode: BevTrackOrientationMode = BevTrackOrientationMode.VELOCITY,
        confirmedTracksOnly: Boolean = false,
        fusedScene: FusedSceneSnapshot? = null,
        fusionDisplayMode: FusionDisplayMode = FusionDisplayMode.RAW_RADAR,
        trackerSourceMode: TrackerSourceMode = TrackerSourceMode.ONBOARD,
        showDogmaGrid: Boolean = false,
        showSceneStructures: Boolean = false,
        customPerception: CustomPerceptionSnapshot? = null
    ) {
        resetCounts()
        val effectiveDecayFrames = decayFrameCount.coerceIn(1, MAX_TRAIL_FRAMES)
        recordTrailFrame(frame, effectiveDecayFrames)
        val isFusionLinked = fusionDisplayMode.isFusionActive && fusedScene?.isVisionLinked == true

        if (widthPx <= 0f || heightPx <= 0f || maxRangeMeters <= 0f) {
            commitAll()
            return
        }

        val resolvedColorMode = colorMode.resolveForView(is3d = true)
        val shaderScheme = BevPanelColorizer.resolveShaderScheme(resolvedColorMode, colorMap)

        // 1. Full 360° Ground Plane Quad (z = 0)
        if (showGrid) {
            val extent = maxRangeMeters * 1.35f
            grid3dPool.put2(-extent, -extent)
            grid3dPool.put2(extent, -extent)
            grid3dPool.put2(extent, extent)
            grid3dPool.put2(-extent, -extent)
            grid3dPool.put2(extent, extent)
            grid3dPool.put2(-extent, extent)
            grid3dVertexCount = 6

            // Project ground range ring labels along centerline (x = 0, y = ringDist, z = 0.2 m)
            val ringStep = BevProjectionMath.computeRingStep(maxRangeMeters)
            var ringDist = ringStep
            var rCount = 0
            while (ringDist <= maxRangeMeters + 0.05f && rCount < 16) {
                if (BevCameraController.projectWorldToScreen(0f, ringDist, 0.15f, mvp3d16, widthPx, heightPx, projXY)) {
                    labelSb.setLength(0)
                    labelSb.append(ringDist.toInt()).append('m')
                    pushCenteredText(
                        text = labelSb,
                        centerX = projXY[0],
                        baselineY = projXY[1],
                        textSizePx = 22f,
                        atlas = atlas,
                        r = 176f / 255f, g = 190f / 255f, b = 197f / 255f, a = 185f / 255f
                    )
                }
                rCount++
                ringDist += ringStep
            }
        }

        // 2. 3D Ego Vehicle Chevron + Wireframe Prism at (0, 0, 0)
        val egoHalfW = 0.75f
        val egoLen = 2.1f
        val egoH = 1.15f
        // Filled cyan ground chevron pointing +Y
        pushTriangle3D(
            0f, egoLen * 0.65f, 0.06f,
            egoHalfW, -egoLen * 0.35f, 0.06f,
            -egoHalfW, -egoLen * 0.35f, 0.06f,
            0.0f, 0.898f, 1.0f, 0.90f
        )
        // Subtle 3D ego wireframe hull
        pushWireBox3D(
            cx = 0f, cy = 0.1f, halfW = egoHalfW, halfL = egoLen * 0.48f, height = egoH,
            yawRad = 0f,
            r = 0.0f, g = 0.898f, b = 1.0f, a = 0.85f
        )

        // 2b. Optional Ego Corridor Rails & TLV 4 Road Boundaries on ground plane (z = 0.04m)
        if (showRoadLanes) {
            packRoadLanes3D(frame, maxRangeMeters)
        }

        // 2c. Optional DOGMa Occupancy Grid + Smooth Average-Width Road Corridor (z = 0.02m)
        if (showDogmaGrid && customPerception != null) {
            packCustomDogma3D(customPerception, maxRangeMeters)
        }
        if (showSceneStructures && customPerception != null) {
            packCustomStructures(customPerception, is3D = true, originX = 0f, originY = 0f, scale = 1f, maxRangeMeters = maxRangeMeters)
        }

        // 3. 3D Clusters (TLV 2) as translucent green ground hexagons at z = 0.08 m
        if (showClusters && frame != null) {
            val clusters = frame.clusters
            for (i in clusters.indices) {
                val c = clusters[i]
                if (c.y >= -2f && c.y <= maxRangeMeters * 1.25f) {
                    val rad = (maxOf(c.xSize, c.ySize) * 0.5f).coerceIn(0.6f, 2.2f)
                    pushGroundHex3D(c.x, c.y, 0.08f, rad, 0.0f, 0.902f, 0.463f, 0.38f)
                    pushGroundHexOutline3D(c.x, c.y, 0.10f, rad, 0.0f, 0.902f, 0.463f, 0.92f)
                    clusterRingCount++
                }
            }
        }

        // 4. 3D Point Cloud Reflections (TLV 1) + Optional Vertical Stixels + Configurable Decay
        if (showRawPoints && frame != null) {
            if (resolvedColorMode == BevPointColorMode.SNR) {
                updateSmartSnrBoundsForFrames(frame, effectiveDecayFrames, dynamicOnly, minSnrFilter, hideOutliers)
            }
            if (effectiveDecayFrames > 1 && trailCount > 0) {
                val renderCount = minOf(effectiveDecayFrames, trailCount)
                val startIdx = trailCount - renderCount
                for (tIdx in startIdx until trailCount) {
                    val tf = trailFrames[tIdx] ?: continue
                    val isNewest = tIdx == trailCount - 1
                    val alpha = computeTrailAlpha(tIdx - startIdx, renderCount)
                    packPoints3D(
                        frame = tf,
                        maxRangeMeters = maxRangeMeters,
                        dynamicOnly = dynamicOnly,
                        minSnrFilter = minSnrFilter,
                        hideOutliers = hideOutliers,
                        resolvedColorMode = resolvedColorMode,
                        shaderScheme = shaderScheme,
                        drawStixels = stixelsEnabled && isNewest,
                        flipZ = flipZ,
                        alpha = alpha
                    )
                }
            } else {
                packPoints3D(
                    frame = frame,
                    maxRangeMeters = maxRangeMeters,
                    dynamicOnly = dynamicOnly,
                    minSnrFilter = minSnrFilter,
                    hideOutliers = hideOutliers,
                    resolvedColorMode = resolvedColorMode,
                    shaderScheme = shaderScheme,
                    drawStixels = stixelsEnabled,
                    flipZ = flipZ,
                    alpha = 1.0f
                )
            }
        }

        // 5. 3D Tracked Targets (TLV 3) + ADAS FCW/ACC 3D Bounding Boxes & Billboard Labels
        if (showTracks && frame != null && trackerSourceMode != TrackerSourceMode.CUSTOM) {
            val packedMatch = BevTrackAssociator.matchPacked(frame, confirmedTracksOnly)
            val matchedFcwIndex = BevTrackAssociator.unpackFcwIndex(packedMatch)
            val matchedAccIndex = BevTrackAssociator.unpackAccIndex(packedMatch)
            val fcwAlert = frame.canOutputs?.fcw
            val tracks = frame.tracks

            for (idx in tracks.indices) {
                val track = tracks[idx]
                if (confirmedTracksOnly && !track.isConfirmedOrCoasted) continue
                val fusedTrack = if (isFusionLinked) fusedScene?.radarStatusByTid?.get(track.tid) else null
                val fStatus = fusedTrack?.status
                if (isFusionLinked &&
                    fusionDisplayMode == FusionDisplayMode.FUSED_CLEAN &&
                    fStatus == FusionTrackStatus.RADAR_CLUTTER_SUPPRESSED
                ) {
                    continue
                }
                val isFcw = idx == matchedFcwIndex
                val isAcc = idx == matchedAccIndex
                val isFused = isFusionLinked && fStatus == FusionTrackStatus.CONFIRMED_FUSED
                val isClutter = isFusionLinked && fStatus == FusionTrackStatus.RADAR_CLUTTER_SUPPRESSED
                val isPassiveDim = isFusionLinked && fStatus == FusionTrackStatus.RADAR_ONLY_PASSIVE
                // Firmware TLV 3 sends majorSize/minorSize as semi-axes (length = 2*major, width = 2*minor);
                // xSize == majorSize & ySize == minorSize in RadarTlvDecoder, so map minor->halfW and major->halfL.
                val halfW = (if (track.minorSize > 0.2f) track.minorSize else 0.40f).coerceIn(0.40f, 3.0f)
                val halfL = (if (track.majorSize > 0.2f) track.majorSize else 0.75f).coerceIn(0.75f, 8.0f)
                val boxH = if (isFcw || isAcc || isFused) 1.70f else 1.50f
                // Radar heading: Velocity-aligned (above 0.6 m/s, 0° when slow/stationary), Fixed parallel (0°),
                // or Raw UART orientationDeg (clockwise positive -> -deg for right-handed Z-up CCW).
                val yawRad = when (trackOrientationMode) {
                    BevTrackOrientationMode.FIXED -> 0f
                    BevTrackOrientationMode.VELOCITY -> {
                        val speedMps = hypot(track.vx, track.vy)
                        if (speedMps >= 0.6f) atan2(-track.vx, track.vy) else 0f
                    }
                    BevTrackOrientationMode.UART -> (-track.orientationDeg * PI / 180.0).toFloat()
                }

                val r: Float; val g: Float; val b: Float
                when {
                    isFcw -> { r = 1.0f; g = 0.090f; b = 0.267f }                // #FF1744
                    isAcc -> { r = 0.0f; g = 0.898f; b = 1.0f }                  // #00E5FF
                    isFused -> { r = 0.0f; g = 0.902f; b = 0.463f }              // #00E676 CONFIRMED_FUSED
                    isClutter -> { r = 0.471f; g = 0.565f; b = 0.612f }          // #78909C Suppressed clutter
                    track.isStationary -> { r = 0.298f; g = 0.686f; b = 0.314f } // #4CAF50 Stationary foliage/wall
                    else -> { r = 1.0f; g = 0.702f; b = 0.0f }                   // #FFB300 Moving vehicle track
                }

                // Translucent ground footprint quad + crisp 12-edge 3D wireframe box
                val fpAlpha = when {
                    isFcw || isAcc -> 0.36f
                    isFused -> 0.34f
                    isClutter -> 0.05f
                    isPassiveDim -> 0.08f
                    track.isStationary -> 0.16f
                    else -> 0.24f
                }
                val boxAlpha = when {
                    isFcw || isAcc -> 0.98f
                    isFused -> 0.98f
                    isClutter -> 0.22f
                    isPassiveDim -> 0.40f
                    track.isStationary -> 0.85f
                    else -> 0.96f
                }
                pushFilledFootprint3D(track.x, track.y, 0.05f, halfW, halfL, yawRad, r, g, b, fpAlpha)
                pushWireBox3D(track.x, track.y, halfW, halfL, boxH, yawRad, r, g, b, boxAlpha)
                trackRingCount++

                // 3D Velocity Vector Arrow (0.75s lookahead)
                val vxM = track.vx * 0.75f
                val vyM = track.vy * 0.75f
                val vLen = hypot(vxM, vyM)
                if (vLen > 0.4f) {
                    val vr: Float; val vg: Float; val vb: Float; val va: Float
                    when {
                        isFcw -> { vr = 1.0f; vg = 0x52 / 255f; vb = 0x52 / 255f; va = 1.0f }
                        isAcc -> { vr = 0x80 / 255f; vg = 0xD8 / 255f; vb = 1.0f; va = 1.0f }
                        isFused -> { vr = 0.0f; vg = 0.902f; vb = 0.463f; va = 1.0f }
                        isClutter -> { vr = 0.471f; vg = 0.565f; vb = 0.612f; va = 0.20f }
                        track.isStationary -> {
                            vr = 0.506f; vg = 0.780f; vb = 0.518f
                            va = if (isPassiveDim) 0.42f else 1.0f
                        }
                        else -> {
                            vr = 1.0f; vg = 0xD5 / 255f; vb = 0x4F / 255f
                            va = if (isPassiveDim) 0.42f else 1.0f
                        }
                    }
                    val zVec = 0.35f
                    val ex = track.x + vxM
                    val ey = track.y + vyM
                    pushLine3D(track.x, track.y, zVec, ex, ey, zVec, vr, vg, vb, va)
                    val ux = vxM / vLen
                    val uy = vyM / vLen
                    val px = -uy
                    val py = ux
                    val headLen = minOf(1.1f, vLen * 0.45f)
                    val headW = headLen * 0.45f
                    pushTriangle3D(
                        ex, ey, zVec,
                        ex - ux * headLen + px * headW, ey - uy * headLen + py * headW, zVec,
                        ex - ux * headLen - px * headW, ey - uy * headLen - py * headW, zVec,
                        vr, vg, vb, va
                    )
                }

                // Billboard track label floating above the 3D bounding box roof
                if (BevCameraController.projectWorldToScreen(track.x, track.y, boxH + 0.55f, mvp3d16, widthPx, heightPx, projXY)) {
                    appendTrackLabel(
                        tid = track.tid,
                        isFcw = isFcw,
                        isAcc = isAcc,
                        isStationary = track.isStationary,
                        centerX = projXY[0],
                        baselineY = projXY[1],
                        atlas = atlas,
                        isFusionLinked = isFusionLinked,
                        fusionStatus = fStatus,
                        semanticTag = fusedTrack?.shortClassTag
                    )
                }
            }

            // Fallback FCW 3D pillar box
            val suppressFcwBanner = isFusionLinked &&
                fusionDisplayMode == FusionDisplayMode.FUSED_CLEAN &&
                fusedScene?.fcwDecision?.level == FusedFcwLevel.SUPPRESSED_CLUTTER_ALERT
            if (!suppressFcwBanner && fcwAlert != null && fcwAlert.stage > 0 && matchedFcwIndex < 0 && fcwAlert.targetY > 0.5f) {
                pushFilledFootprint3D(fcwAlert.targetX, fcwAlert.targetY, 0.06f, 1.0f, 1.6f, 0f, 1.0f, 0.090f, 0.267f, 0.35f)
                pushWireBox3D(fcwAlert.targetX, fcwAlert.targetY, 1.0f, 1.6f, 1.85f, 0f, 1.0f, 0.090f, 0.267f, 1.0f)
                trackRingCount++
                if (BevCameraController.projectWorldToScreen(fcwAlert.targetX, fcwAlert.targetY, 2.35f, mvp3d16, widthPx, heightPx, projXY)) {
                    labelSb.setLength(0)
                    labelSb.append("[FCW S").append(fcwAlert.stage).append(']')
                    pushCenteredText(
                        text = labelSb,
                        centerX = projXY[0],
                        baselineY = projXY[1],
                        textSizePx = 24f,
                        atlas = atlas,
                        r = 1.0f, g = 82f / 255f, b = 82f / 255f, a = 1.0f
                    )
                }
            }

            if (!suppressFcwBanner && fcwAlert != null && fcwAlert.stage > 0) {
                pushFcwBanner(fcwAlert.stage, fcwAlert.ttcSec, fcwAlert.targetY, widthPx * 0.5f, atlas)
            }
        }

        packVisionTracks3D(visionTracks, visionRelCamSin, visionRelCamCos, fusedScene, isFusionLinked)

        if (showTracks && trackerSourceMode.needsCustomEngine && customPerception != null) {
            packCustomTracks3D(
                snap = customPerception,
                widthPx = widthPx,
                heightPx = heightPx,
                maxRangeMeters = maxRangeMeters,
                mvp3d16 = mvp3d16,
                atlas = atlas,
                confirmedTracksOnly = confirmedTracksOnly
            )
        }

        finalizeCountsAndCommit()
    }

    private fun packVisionTracks2D(
        visionTracks: List<VisionTrackedObject>,
        originX: Float,
        originY: Float,
        scale: Float,
        canvasWidth: Float,
        fusedScene: FusedSceneSnapshot? = null,
        isFusionLinked: Boolean = false
    ) {
        for (idx in visionTracks.indices) {
            val trk = visionTracks[idx]
            if (trk.status == VisionTrackStatus.TENTATIVE || !trk.hasGroundProjection) continue
            // Deduplicate: hide separate magenta Vision box when fused into a unified #00E676 Radar+Vision box
            if (isFusionLinked &&
                fusedScene?.visionStatusById?.get(trk.trackId)?.status == FusionTrackStatus.CONFIRMED_FUSED
            ) {
                continue
            }
            val tx = originX + trk.xM * scale
            val ty = originY - trk.yM * scale
            if (ty !in 0f..originY || tx !in 0f..canvasWidth) continue

            val halfW: Float
            val halfL: Float
            when (trk.label.lowercase()) {
                "truck", "bus" -> { halfW = 1.25f; halfL = 4.0f }
                "motorcycle", "bicycle" -> { halfW = 0.45f; halfL = 1.0f }
                "person" -> { halfW = 0.35f; halfL = 0.35f }
                else -> { halfW = 0.90f; halfL = 2.1f }
            }
            val pxHalfW = maxOf(8f, halfW * scale)
            val pxHalfL = maxOf(10f, halfL * scale)
            val alpha = if (trk.status == VisionTrackStatus.COASTING) 0.50f else 0.90f
            val r = 0.851f
            val g = 0.275f
            val b = 0.937f

            val xL = tx - pxHalfW
            val xR = tx + pxHalfW
            val yT = ty - pxHalfL
            val yB = ty + pxHalfL
            pushThickSegment2D(xL, yT, xR, yT, 0.9f, r, g, b, alpha)
            pushThickSegment2D(xR, yT, xR, yB, 0.9f, r, g, b, alpha)
            pushThickSegment2D(xR, yB, xL, yB, 0.9f, r, g, b, alpha)
            pushThickSegment2D(xL, yB, xL, yT, 0.9f, r, g, b, alpha)
        }
    }

    private fun packVisionTracks3D(
        visionTracks: List<VisionTrackedObject>,
        relCamSin: Float = 0f,
        relCamCos: Float = 1f,
        fusedScene: FusedSceneSnapshot? = null,
        isFusionLinked: Boolean = false
    ) {
        val boxYawRad = -kotlin.math.atan2(relCamSin.toDouble(), relCamCos.toDouble()).toFloat()
        for (idx in visionTracks.indices) {
            val trk = visionTracks[idx]
            if (trk.status == VisionTrackStatus.TENTATIVE || !trk.hasGroundProjection) continue
            // Deduplicate: hide separate magenta Vision box when fused into a unified #00E676 Radar+Vision box
            if (isFusionLinked &&
                fusedScene?.visionStatusById?.get(trk.trackId)?.status == FusionTrackStatus.CONFIRMED_FUSED
            ) {
                continue
            }

            val halfW: Float
            val halfL: Float
            val boxH: Float
            when (trk.label.lowercase()) {
                "truck", "bus" -> { halfW = 1.25f; halfL = 4.0f; boxH = 2.60f }
                "motorcycle", "bicycle" -> { halfW = 0.45f; halfL = 1.0f; boxH = 1.25f }
                "person" -> { halfW = 0.35f; halfL = 0.35f; boxH = 1.70f }
                else -> { halfW = 0.90f; halfL = 2.1f; boxH = 1.45f }
            }
            val wx = trk.xM * relCamCos + trk.yM * relCamSin
            val wy = -trk.xM * relCamSin + trk.yM * relCamCos
            val alpha = if (trk.status == VisionTrackStatus.COASTING) 0.50f else 0.90f
            pushWireBox3D(
                cx = wx,
                cy = wy,
                halfW = halfW,
                halfL = halfL,
                height = boxH,
                yawRad = boxYawRad,
                r = 0.851f,
                g = 0.275f,
                b = 0.937f,
                a = alpha
            )
        }
    }

    private fun packPoints2D(
        frame: RadarFrame,
        originX: Float,
        originY: Float,
        scale: Float,
        w: Float,
        maxRangeMeters: Float,
        dynamicOnly: Boolean,
        minSnrFilter: Boolean,
        hideOutliers: Boolean,
        resolvedColorMode: BevPointColorMode,
        flipZ: Boolean,
        alpha: Float
    ) {
        val points = frame.points
        for (i in points.indices) {
            val pt = points[i]
            if ((!dynamicOnly || abs(pt.doppler) > DOPPLER_STATIONARY_THRESH) &&
                (!minSnrFilter || pt.snrDb >= MIN_SNR_DB) &&
                (!hideOutliers || !pt.isOutlier)
            ) {
                val px = originX + pt.x * scale
                val py = originY - pt.y * scale
                if (py in 0f..originY && px in 0f..w) {
                    val rawZ = if (flipZ) -pt.z else pt.z
                    val scalar = BevPanelColorizer.normalizeScalar(
                        resolvedMode = resolvedColorMode,
                        forwardY = pt.y,
                        z = rawZ,
                        dopplerMps = pt.doppler,
                        snrDb = pt.snrDb,
                        clusterId = pt.clusterId,
                        isOutlier = pt.isOutlier,
                        maxRangeM = maxRangeMeters,
                        snrMinDb = currentSnrMinDb,
                        snrMaxDb = currentSnrMaxDb
                    )
                    pointsPool.put5(px, py, 0f, scalar, alpha)
                    pointCount++
                }
            }
        }
    }

    private fun packPoints3D(
        frame: RadarFrame,
        maxRangeMeters: Float,
        dynamicOnly: Boolean,
        minSnrFilter: Boolean,
        hideOutliers: Boolean,
        resolvedColorMode: BevPointColorMode,
        shaderScheme: Int,
        drawStixels: Boolean,
        flipZ: Boolean,
        alpha: Float
    ) {
        val points = frame.points
        for (i in points.indices) {
            val pt = points[i]
            if (!pt.x.isFinite() || !pt.y.isFinite() || !pt.z.isFinite()) continue
            if ((!dynamicOnly || abs(pt.doppler) > DOPPLER_STATIONARY_THRESH) &&
                (!minSnrFilter || pt.snrDb >= MIN_SNR_DB) &&
                (!hideOutliers || !pt.isOutlier)
            ) {
                val rawZ = if (flipZ) -pt.z else pt.z
                val scalar = BevPanelColorizer.normalizeScalar(
                    resolvedMode = resolvedColorMode,
                    forwardY = pt.y,
                    z = rawZ,
                    dopplerMps = pt.doppler,
                    snrDb = pt.snrDb,
                    clusterId = pt.clusterId,
                    isOutlier = pt.isOutlier,
                    maxRangeM = maxRangeMeters,
                    snrMinDb = currentSnrMinDb,
                    snrMaxDb = currentSnrMaxDb
                )
                // Preserve full raw 3D elevation (matching Foxglove, zero ceiling/floor clipping);
                // only nudge exact zero-plane detections slightly above z=0 to avoid Z-fighting with the ground grid.
                val elevZ = if (abs(rawZ) < 0.03f) 0.05f else rawZ
                pointsPool.put5(pt.x, pt.y, elevZ, scalar, alpha)
                pointCount++

                if (drawStixels && abs(rawZ) >= 0.15f) {
                    BevPanelColorizer.evalPointRgb(shaderScheme, scalar, scratchStixelRgb)
                    pushLine3D(
                        pt.x, pt.y, 0.04f,
                        pt.x, pt.y, elevZ,
                        scratchStixelRgb[0], scratchStixelRgb[1], scratchStixelRgb[2],
                        0.38f * alpha
                    )
                }
            }
        }
    }

    private fun packRoadLanes2D(
        frame: RadarFrame?,
        originX: Float,
        originY: Float,
        scale: Float,
        maxRangeMeters: Float
    ) {
        val laneEndM = minOf(maxRangeMeters, 80f)
        if (laneEndM <= 1.0f) return

        // FCW corridor rails (+/- 1.5 m from radar boresight centerline)
        val fcwHalfW = 1.5f * scale
        val y0 = originY - 1.0f * scale
        val y1 = originY - laneEndM * scale
        pushLine3D(originX - fcwHalfW, y0, 0f, originX - fcwHalfW, y1, 0f, 0.0f, 0.72f, 1.0f, 0.45f)
        pushLine3D(originX + fcwHalfW, y0, 0f, originX + fcwHalfW, y1, 0f, 0.0f, 0.72f, 1.0f, 0.45f)

        // TLV 4 road boundaries dynamically populated from radar board (leftX < 0, rightX > 0)
        val diag = frame?.diagnostics ?: return
        val leftX = diag.roadBoundaryLeftX
        if (leftX.isFinite() && leftX in -30.0f..-0.2f) {
            val sx = originX + leftX * scale
            pushLine3D(sx, originY, 0f, sx, y1, 0f, 0.463f, 1.0f, 0.012f, 0.78f)
        }
        val rightX = diag.roadBoundaryRightX
        if (rightX.isFinite() && rightX in 0.2f..30.0f) {
            val sx = originX + rightX * scale
            pushLine3D(sx, originY, 0f, sx, y1, 0f, 0.463f, 1.0f, 0.012f, 0.78f)
        }
    }

    private fun packRoadLanes3D(
        frame: RadarFrame?,
        maxRangeMeters: Float
    ) {
        val laneEndM = minOf(maxRangeMeters, 80f)
        if (laneEndM <= 1.0f) return

        // FCW corridor rails (+/- 1.5 m from radar boresight centerline) on ground plane
        pushLine3D(-1.5f, 1.0f, 0.04f, -1.5f, laneEndM, 0.04f, 0.0f, 0.72f, 1.0f, 0.50f)
        pushLine3D(1.5f, 1.0f, 0.04f, 1.5f, laneEndM, 0.04f, 0.0f, 0.72f, 1.0f, 0.50f)

        // TLV 4 road boundaries dynamically populated from radar board (#76FF03 bright green)
        val diag = frame?.diagnostics ?: return
        val leftX = diag.roadBoundaryLeftX
        if (leftX.isFinite() && leftX in -30.0f..-0.2f) {
            pushLine3D(leftX, 0.5f, 0.05f, leftX, laneEndM, 0.05f, 0.463f, 1.0f, 0.012f, 0.85f)
        }
        val rightX = diag.roadBoundaryRightX
        if (rightX.isFinite() && rightX in 0.2f..30.0f) {
            pushLine3D(rightX, 0.5f, 0.05f, rightX, laneEndM, 0.05f, 0.463f, 1.0f, 0.012f, 0.85f)
        }
    }

    private fun packCustomDogma2D(
        snap: CustomPerceptionSnapshot,
        originX: Float,
        originY: Float,
        scale: Float,
        canvasWidth: Float,
        maxRangeMeters: Float
    ) {
        // 1) Smooth average-width drivable road corridor ribbon
        val corr = snap.corridorFlat
        if (corr.size >= 180) {
            val maxBin = minOf(59, maxRangeMeters.toInt())
            for (b in 1 until maxBin) {
                val y0 = (b + 1).toFloat()
                val y1 = (b + 2).toFloat()
                val xl0 = corr[60 + b]
                val xl1 = corr[60 + b + 1]
                val xr0 = corr[120 + b]
                val xr1 = corr[120 + b + 1]
                if (!xl0.isFinite() || !xl1.isFinite() || !xr0.isFinite() || !xr1.isFinite()) continue
                val sxL0 = originX + xl0 * scale; val sy0 = originY - y0 * scale
                val sxR0 = originX + xr0 * scale
                val sxL1 = originX + xl1 * scale; val sy1 = originY - y1 * scale
                val sxR1 = originX + xr1 * scale
                pushTriangle2D(sxL0, sy0, sxR0, sy0, sxR1, sy1, 0.58f, 0.22f, 0.85f, 0.14f)
                pushTriangle2D(sxL0, sy0, sxR1, sy1, sxL1, sy1, 0.58f, 0.22f, 0.85f, 0.14f)
                pushLine3D(sxL0, sy0, 0f, sxL1, sy1, 0f, 0.72f, 0.42f, 0.98f, 0.55f)
                pushLine3D(sxR0, sy0, 0f, sxR1, sy1, 0f, 0.72f, 0.42f, 0.98f, 0.55f)
            }
        }

        // 2) Occupied DOGMa cells (0.5m x 0.5m) colored by semantic cell_class
        val cells = snap.occupiedCellsFlat
        val nCells = snap.occupiedCellCount
        val halfCellPx = maxOf(1.5f, 0.25f * scale)
        for (i in 0 until nCells) {
            val off = i * 4
            val cxM = cells[off]
            val cyM = cells[off + 1]
            if (cyM > maxRangeMeters) continue
            val sx = originX + cxM * scale
            val sy = originY - cyM * scale
            if (sy !in 0f..originY || sx !in 0f..canvasWidth) continue
            val cls = cells[off + 2].toInt()
            val prob = cells[off + 3].coerceIn(0.55f, 1.0f)
            val a = 0.22f + 0.45f * ((prob - 0.55f) / 0.45f)
            val r: Float; val g: Float; val b: Float
            when (cls) {
                3 -> { r = 0.96f; g = 0.26f; b = 0.36f }  // WALL / GUARDRAIL (crimson)
                6 -> { r = 0.67f; g = 0.28f; b = 0.96f }  // BUILDING (violet)
                1 -> { r = 0.22f; g = 0.78f; b = 0.36f }  // FOLIAGE (green)
                2 -> { r = 0.25f; g = 0.68f; b = 0.98f }  // OVERHEAD (sky blue)
                else -> { r = 1.0f; g = 0.68f; b = 0.16f } // STATIC OBJECT (amber)
            }
            val x0 = sx - halfCellPx; val x1 = sx + halfCellPx
            val y0 = sy - halfCellPx; val y1 = sy + halfCellPx
            pushTriangle2D(x0, y0, x1, y0, x1, y1, r, g, b, a)
            pushTriangle2D(x0, y0, x1, y1, x0, y1, r, g, b, a)
        }
    }

    private fun packCustomDogma3D(
        snap: CustomPerceptionSnapshot,
        maxRangeMeters: Float
    ) {
        val corr = snap.corridorFlat
        if (corr.size >= 180) {
            val maxBin = minOf(59, maxRangeMeters.toInt())
            val zRib = 0.018f
            for (b in 1 until maxBin) {
                val y0 = (b + 1).toFloat()
                val y1 = (b + 2).toFloat()
                val xl0 = corr[60 + b]
                val xl1 = corr[60 + b + 1]
                val xr0 = corr[120 + b]
                val xr1 = corr[120 + b + 1]
                if (!xl0.isFinite() || !xl1.isFinite() || !xr0.isFinite() || !xr1.isFinite()) continue
                pushTriangle3D(xl0, y0, zRib, xr0, y0, zRib, xr1, y1, zRib, 0.58f, 0.22f, 0.85f, 0.18f)
                pushTriangle3D(xl0, y0, zRib, xr1, y1, zRib, xl1, y1, zRib, 0.58f, 0.22f, 0.85f, 0.18f)
                pushLine3D(xl0, y0, 0.03f, xl1, y1, 0.03f, 0.72f, 0.42f, 0.98f, 0.62f)
                pushLine3D(xr0, y0, 0.03f, xr1, y1, 0.03f, 0.72f, 0.42f, 0.98f, 0.62f)
            }
        }

        val cells = snap.occupiedCellsFlat
        val nCells = snap.occupiedCellCount
        val zCell = 0.028f
        for (i in 0 until nCells) {
            val off = i * 4
            val cxM = cells[off]
            val cyM = cells[off + 1]
            if (cyM > maxRangeMeters) continue
            val cls = cells[off + 2].toInt()
            val prob = cells[off + 3].coerceIn(0.55f, 1.0f)
            val a = 0.28f + 0.50f * ((prob - 0.55f) / 0.45f)
            val r: Float; val g: Float; val b: Float
            when (cls) {
                3 -> { r = 0.96f; g = 0.26f; b = 0.36f }
                6 -> { r = 0.67f; g = 0.28f; b = 0.96f }
                1 -> { r = 0.22f; g = 0.78f; b = 0.36f }
                2 -> { r = 0.25f; g = 0.68f; b = 0.98f }
                else -> { r = 1.0f; g = 0.68f; b = 0.16f }
            }
            pushFilledFootprint3D(cxM, cyM, zCell, 0.24f, 0.24f, 0f, r, g, b, a)
        }
    }

    /**
     * Packs DOGMa SceneClassifier footprints (`WALL`, `BUILDING`, `HARD_GUARD`, `ROAD_OBJECT`,
     * `POLE_EXEMPT`, `FOLIAGE_CURB`) as light, low-opacity, borderless filled oriented rectangles.
     */
    private fun packCustomStructures(
        snap: CustomPerceptionSnapshot,
        is3D: Boolean,
        originX: Float,
        originY: Float,
        scale: Float,
        maxRangeMeters: Float
    ) {
        val structs = snap.structuresFlat
        val stride = 10
        val n = structs.size / stride
        if (n <= 0) return

        val zPlane = 0.025f
        for (i in 0 until n) {
            val off = i * stride
            val label = structs[off].toInt()
            val cx = structs[off + 2]
            val cy = structs[off + 3]
            if (cy < -2f || cy > maxRangeMeters * 1.15f) continue

            val minHalf = if (label == 4) 0.45f else 0.25f
            val halfMaj = maxOf(minHalf, structs[off + 4] * 0.5f)
            val halfMin = maxOf(minHalf, structs[off + 5] * 0.5f)
            val ang = structs[off + 6]
            val ca = cos(ang)
            val sa = sin(ang)
            val ux = ca * halfMaj
            val uy = sa * halfMaj
            val vx = -sa * halfMin
            val vy = ca * halfMin

            val r: Float; val g: Float; val b: Float; val a: Float
            when (label) {
                0 -> { r = 0.67f; g = 0.28f; b = 0.96f; a = 0.16f } // BUILDING (violet)
                1 -> { r = 0.96f; g = 0.26f; b = 0.36f; a = 0.15f } // WALL (crimson)
                2 -> { r = 1.00f; g = 0.42f; b = 0.18f; a = 0.18f } // HARD_GUARD (orange-red)
                3 -> { r = 1.00f; g = 0.68f; b = 0.16f; a = 0.15f } // ROAD_OBJECT (amber)
                4 -> { r = 0.00f; g = 0.90f; b = 1.00f; a = 0.26f } // POLE_EXEMPT (cyan)
                5 -> { r = 0.22f; g = 0.78f; b = 0.36f; a = 0.14f } // FOLIAGE_CURB (green)
                else -> { r = 0.65f; g = 0.75f; b = 0.85f; a = 0.14f }
            }

            val x0 = cx - ux - vx; val y0 = cy - uy - vy
            val x1 = cx + ux - vx; val y1 = cy + uy - vy
            val x2 = cx + ux + vx; val y2 = cy + uy + vy
            val x3 = cx - ux + vx; val y3 = cy - uy + vy
            val outAlpha = if (label == 4) 0.78f else 0.65f

            if (is3D) {
                pushTriangle3D(x0, y0, zPlane, x1, y1, zPlane, x2, y2, zPlane, r, g, b, a)
                pushTriangle3D(x0, y0, zPlane, x2, y2, zPlane, x3, y3, zPlane, r, g, b, a)
                val zLine = zPlane + 0.004f
                pushLine3D(x0, y0, zLine, x1, y1, zLine, r, g, b, outAlpha)
                pushLine3D(x1, y1, zLine, x2, y2, zLine, r, g, b, outAlpha)
                pushLine3D(x2, y2, zLine, x3, y3, zLine, r, g, b, outAlpha)
                pushLine3D(x3, y3, zLine, x0, y0, zLine, r, g, b, outAlpha)
            } else {
                val sx0 = originX + x0 * scale; val sy0 = originY - y0 * scale
                val sx1 = originX + x1 * scale; val sy1 = originY - y1 * scale
                val sx2 = originX + x2 * scale; val sy2 = originY - y2 * scale
                val sx3 = originX + x3 * scale; val sy3 = originY - y3 * scale
                pushTriangle2D(sx0, sy0, sx1, sy1, sx2, sy2, r, g, b, a)
                pushTriangle2D(sx0, sy0, sx2, sy2, sx3, sy3, r, g, b, a)
                pushLine3D(sx0, sy0, 0f, sx1, sy1, 0f, r, g, b, outAlpha)
                pushLine3D(sx1, sy1, 0f, sx2, sy2, 0f, r, g, b, outAlpha)
                pushLine3D(sx2, sy2, 0f, sx3, sy3, 0f, r, g, b, outAlpha)
                pushLine3D(sx3, sy3, 0f, sx0, sy0, 0f, r, g, b, outAlpha)
            }
        }
    }

    private fun packCustomTracks2D(
        snap: CustomPerceptionSnapshot,
        originX: Float,
        originY: Float,
        scale: Float,
        canvasWidth: Float,
        atlas: BevGlyphAtlasMetrics,
        confirmedTracksOnly: Boolean
    ) {
        val tracks = snap.tracks
        for (i in tracks.indices) {
            val t = tracks[i]
            if (confirmedTracksOnly && !t.isConfirmedOrCoasted) continue
            val tx = originX + t.x * scale
            val ty = originY - t.y * scale
            if (ty !in 0f..originY || tx !in 0f..canvasWidth) continue

            val halfW = maxOf(6f, (t.minorSize * 0.5f) * scale)
            val halfL = maxOf(7f, (t.majorSize * 0.5f) * scale)
            val clsHint = if (i < snap.trackClassHints.size) snap.trackClassHints[i] else if (t.isStationary) 3 else 1
            val r: Float; val g: Float; val b: Float; val pfx: Char; val clsTag: String
            when (clsHint) {
                6 -> { r = 1.00f; g = 0.90f; b = 0.12f; pfx = if (t.tid >= 20001) 'P' else 'S'; clsTag = "POLE" }
                7 -> { r = 0.95f; g = 0.18f; b = 0.26f; pfx = if (t.tid >= 20001) 'W' else 'S'; clsTag = "BARR" }
                4 -> { r = 1.00f; g = 0.45f; b = 0.08f; pfx = 'S'; clsTag = "PRK" }
                8 -> { r = 0.00f; g = 0.90f; b = 1.00f; pfx = 'D'; clsTag = "CAR" }
                9 -> { r = 0.12f; g = 0.55f; b = 1.00f; pfx = 'D'; clsTag = "TRK" }
                10 -> { r = 0.85f; g = 0.35f; b = 1.00f; pfx = 'D'; clsTag = "2W" }
                11 -> { r = 1.00f; g = 0.22f; b = 0.62f; pfx = 'D'; clsTag = "PED" }
                2 -> { r = 1.00f; g = 0.25f; b = 0.75f; pfx = 'D'; clsTag = "VRU" }
                3, 5 -> { r = 1.00f; g = 0.72f; b = 0.08f; pfx = 'S'; clsTag = "HAZ" }
                else -> if (t.isStationary) {
                    r = 1.00f; g = 0.72f; b = 0.08f; pfx = 'S'; clsTag = "HAZ"
                } else {
                    r = 0.00f; g = 0.90f; b = 1.00f; pfx = 'D'; clsTag = "VEH"
                }
            }
            val a = if (t.isConfirmedOrCoasted) 0.95f else 0.45f
            val xL = tx - halfW; val xR = tx + halfW
            val yT = ty - halfL; val yB = ty + halfL
            pushThickSegment2D(xL, yT, xR, yT, 1.3f, r, g, b, a)
            pushThickSegment2D(xR, yT, xR, yB, 1.3f, r, g, b, a)
            pushThickSegment2D(xR, yB, xL, yB, 1.3f, r, g, b, a)
            pushThickSegment2D(xL, yB, xL, yT, 1.3f, r, g, b, a)

            if (!t.isStationary) {
                val vxPx = t.vx * scale * 0.5f
                val vyPx = -t.vy * scale * 0.5f
                if (hypot(vxPx, vyPx) > 4f) {
                    pushLine3D(tx, ty, 0f, tx + vxPx, ty + vyPx, 0f, r, g, b, a)
                }
            }

            labelSb.setLength(0)
            labelSb.append(pfx).append(t.tid).append(' ').append(clsTag)
            pushCenteredText(
                text = labelSb,
                centerX = tx,
                baselineY = yT - 5f,
                textSizePx = 22f,
                atlas = atlas,
                r = r, g = g, b = b, a = a
            )
        }
    }

    private fun packCustomTracks3D(
        snap: CustomPerceptionSnapshot,
        widthPx: Float,
        heightPx: Float,
        maxRangeMeters: Float,
        mvp3d16: FloatArray,
        atlas: BevGlyphAtlasMetrics,
        confirmedTracksOnly: Boolean
    ) {
        val tracks = snap.tracks
        for (i in tracks.indices) {
            val t = tracks[i]
            if (confirmedTracksOnly && !t.isConfirmedOrCoasted) continue
            if (t.y < 0.5f || t.y > maxRangeMeters * 1.25f) continue

            val halfW = (t.minorSize * 0.5f).coerceIn(0.4f, 3.0f)
            val halfL = (t.majorSize * 0.5f).coerceIn(0.45f, 7.0f)
            val clsHint = if (i < snap.trackClassHints.size) snap.trackClassHints[i] else if (t.isStationary) 3 else 1
            val r: Float; val g: Float; val b: Float; val pfx: Char; val clsTag: String; val boxH: Float
            when (clsHint) {
                6 -> { r = 1.00f; g = 0.90f; b = 0.12f; pfx = if (t.tid >= 20001) 'P' else 'S'; clsTag = "POLE"; boxH = 2.60f }
                7 -> { r = 0.95f; g = 0.18f; b = 0.26f; pfx = if (t.tid >= 20001) 'W' else 'S'; clsTag = "BARR"; boxH = 1.80f }
                4 -> { r = 1.00f; g = 0.45f; b = 0.08f; pfx = 'S'; clsTag = "PRK"; boxH = 1.50f }
                8 -> { r = 0.00f; g = 0.90f; b = 1.00f; pfx = 'D'; clsTag = "CAR"; boxH = 1.55f }
                9 -> { r = 0.12f; g = 0.55f; b = 1.00f; pfx = 'D'; clsTag = "TRK"; boxH = 2.65f }
                10 -> { r = 0.85f; g = 0.35f; b = 1.00f; pfx = 'D'; clsTag = "2W"; boxH = 1.45f }
                11 -> { r = 1.00f; g = 0.22f; b = 0.62f; pfx = 'D'; clsTag = "PED"; boxH = 1.70f }
                2 -> { r = 1.00f; g = 0.25f; b = 0.75f; pfx = 'D'; clsTag = "VRU"; boxH = 1.65f }
                3, 5 -> { r = 1.00f; g = 0.72f; b = 0.08f; pfx = 'S'; clsTag = "HAZ"; boxH = 1.25f }
                else -> if (t.isStationary) {
                    r = 1.00f; g = 0.72f; b = 0.08f; pfx = 'S'; clsTag = "HAZ"; boxH = 1.25f
                } else {
                    r = 0.00f; g = 0.90f; b = 1.00f; pfx = 'D'; clsTag = "VEH"; boxH = 1.65f
                }
            }
            val yawRad = (-t.orientationDeg * (Math.PI / 180.0)).toFloat()
            val a = if (t.isConfirmedOrCoasted) 0.95f else 0.45f

            pushFilledFootprint3D(t.x, t.y, 0.05f, halfW, halfL, yawRad, r, g, b, a * 0.28f)
            pushWireBox3D(t.x, t.y, halfW, halfL, boxH, yawRad, r, g, b, a)

            if (!t.isStationary) {
                val vxM = t.vx * 0.6f
                val vyM = t.vy * 0.6f
                val vLen = hypot(vxM, vyM)
                if (vLen > 0.4f) {
                    pushLine3D(t.x, t.y, 0.40f, t.x + vxM, t.y + vyM, 0.40f, r, g, b, a)
                }
            }

            if (BevCameraController.projectWorldToScreen(t.x, t.y, boxH + 0.45f, mvp3d16, widthPx, heightPx, projXY)) {
                labelSb.setLength(0)
                labelSb.append(pfx).append(t.tid).append(' ').append(clsTag)
                pushCenteredText(
                    text = labelSb,
                    centerX = projXY[0],
                    baselineY = projXY[1],
                    textSizePx = 22f,
                    atlas = atlas,
                    r = r, g = g, b = b, a = a
                )
            }
        }
    }

    private fun appendTrackLabel(
        tid: Int,
        isFcw: Boolean,
        isAcc: Boolean,
        isStationary: Boolean,
        centerX: Float,
        baselineY: Float,
        atlas: BevGlyphAtlasMetrics,
        isFusionLinked: Boolean = false,
        fusionStatus: FusionTrackStatus? = null,
        semanticTag: String? = null
    ) {
        labelSb.setLength(0)
        if (isFusionLinked) {
            // Declutter Fusion modes: hide noisy radar #ID labels on unfused passive & clutter tracks
            val isFused = fusionStatus == FusionTrackStatus.CONFIRMED_FUSED
            if (!isFused && !isFcw && !isAcc) return
            if (isFused) {
                labelSb.append(semanticTag ?: "OBJ")
                when {
                    isFcw && isAcc -> labelSb.append(" [FCW+ACC]")
                    isFcw -> labelSb.append(" [FCW]")
                    isAcc -> labelSb.append(" [ACC]")
                }
            } else {
                when {
                    isFcw && isAcc -> labelSb.append("[FCW+ACC]")
                    isFcw -> labelSb.append("[FCW]")
                    isAcc -> labelSb.append("[ACC]")
                }
            }
        } else {
            labelSb.append('#').append(tid)
            when {
                isFcw && isAcc -> labelSb.append(" [FCW+ACC]")
                isFcw -> labelSb.append(" [FCW]")
                isAcc -> labelSb.append(" [ACC]")
            }
        }
        val lr: Float; val lg: Float; val lb: Float
        when {
            isFcw -> { lr = 1.0f; lg = 82f / 255f; lb = 82f / 255f }
            isAcc -> { lr = 128f / 255f; lg = 216f / 255f; lb = 1.0f }
            isFusionLinked && fusionStatus == FusionTrackStatus.CONFIRMED_FUSED -> {
                lr = 105f / 255f; lg = 240f / 255f; lb = 174f / 255f // #69F0AE crisp emerald label
            }
            isStationary -> { lr = 129f / 255f; lg = 199f / 255f; lb = 132f / 255f }
            else -> { lr = 1.0f; lg = 1.0f; lb = 1.0f }
        }
        pushCenteredText(
            text = labelSb,
            centerX = centerX,
            baselineY = baselineY,
            textSizePx = 24f,
            atlas = atlas,
            r = lr, g = lg, b = lb, a = 1.0f
        )
    }

    private fun pushFcwBanner(
        stage: Int,
        ttcSec: Float,
        targetY: Float,
        centerX: Float,
        atlas: BevGlyphAtlasMetrics
    ) {
        labelSb.setLength(0)
        if (stage == 2) {
            labelSb.append("FCW HAZARD: AUDIBLE ALERT")
        } else {
            labelSb.append("FCW: VISUAL WARNING")
        }
        if (ttcSec > 0f) {
            labelSb.append(" \u2022 TTC ")
            appendOneDecimal(labelSb, ttcSec)
            labelSb.append('s')
        }
        if (targetY > 0f) {
            labelSb.append(" \u2022 ")
            appendOneDecimal(labelSb, targetY)
            labelSb.append('m')
        }
        pushCenteredText(
            text = labelSb,
            centerX = centerX,
            baselineY = 24f,
            textSizePx = 26f,
            atlas = atlas,
            r = 1.0f, g = 23f / 255f, b = 68f / 255f, a = 240f / 255f
        )
    }

    private fun resetCounts() {
        pointsPool.clear()
        ringsPool.clear()
        solidPool.clear()
        linesPool.clear()
        grid3dPool.clear()
        textPool.clear()
        pointCount = 0
        clusterRingCount = 0
        trackRingCount = 0
        totalRingCount = 0
        solidVertexCount = 0
        lineVertexCount = 0
        grid3dVertexCount = 0
        textVertexCount = 0
    }

    private fun finalizeCountsAndCommit() {
        totalRingCount = clusterRingCount + trackRingCount
        solidVertexCount = solidPool.floatCount / SOLID_VERTEX_FLOATS
        lineVertexCount = linesPool.floatCount / LINE_VERTEX_FLOATS
        textVertexCount = textPool.floatCount / TEXT_VERTEX_FLOATS
        commitAll()
    }

    private fun commitAll() {
        pointsPool.commitToDirectBuffer()
        ringsPool.commitToDirectBuffer()
        solidPool.commitToDirectBuffer()
        linesPool.commitToDirectBuffer()
        grid3dPool.commitToDirectBuffer()
        textPool.commitToDirectBuffer()
    }

    private fun pushTriangle2D(
        x0: Float, y0: Float,
        x1: Float, y1: Float,
        x2: Float, y2: Float,
        r: Float, g: Float, b: Float, a: Float
    ) {
        solidPool.put7(x0, y0, 0f, r, g, b, a)
        solidPool.put7(x1, y1, 0f, r, g, b, a)
        solidPool.put7(x2, y2, 0f, r, g, b, a)
    }

    private fun pushTriangle3D(
        x0: Float, y0: Float, z0: Float,
        x1: Float, y1: Float, z1: Float,
        x2: Float, y2: Float, z2: Float,
        r: Float, g: Float, b: Float, a: Float
    ) {
        solidPool.put7(x0, y0, z0, r, g, b, a)
        solidPool.put7(x1, y1, z1, r, g, b, a)
        solidPool.put7(x2, y2, z2, r, g, b, a)
    }

    private fun pushLine3D(
        x0: Float, y0: Float, z0: Float,
        x1: Float, y1: Float, z1: Float,
        r: Float, g: Float, b: Float, a: Float
    ) {
        linesPool.put7(x0, y0, z0, r, g, b, a)
        linesPool.put7(x1, y1, z1, r, g, b, a)
    }

    private fun pushFilledFootprint3D(
        cx: Float, cy: Float, z: Float,
        halfW: Float, halfL: Float,
        yawRad: Float,
        r: Float, g: Float, b: Float, a: Float
    ) {
        val c = cos(yawRad)
        val s = sin(yawRad)
        val x0 = cx + (-halfW * c - (-halfL) * s); val y0 = cy + (-halfW * s + (-halfL) * c)
        val x1 = cx + (halfW * c - (-halfL) * s);  val y1 = cy + (halfW * s + (-halfL) * c)
        val x2 = cx + (halfW * c - halfL * s);     val y2 = cy + (halfW * s + halfL * c)
        val x3 = cx + (-halfW * c - halfL * s);    val y3 = cy + (-halfW * s + halfL * c)
        pushTriangle3D(x0, y0, z, x1, y1, z, x2, y2, z, r, g, b, a)
        pushTriangle3D(x0, y0, z, x2, y2, z, x3, y3, z, r, g, b, a)
    }

    private fun pushWireBox3D(
        cx: Float, cy: Float,
        halfW: Float, halfL: Float, height: Float,
        yawRad: Float,
        r: Float, g: Float, b: Float, a: Float
    ) {
        val c = cos(yawRad)
        val s = sin(yawRad)
        val x0 = cx + (-halfW * c - (-halfL) * s); val y0 = cy + (-halfW * s + (-halfL) * c)
        val x1 = cx + (halfW * c - (-halfL) * s);  val y1 = cy + (halfW * s + (-halfL) * c)
        val x2 = cx + (halfW * c - halfL * s);     val y2 = cy + (halfW * s + halfL * c)
        val x3 = cx + (-halfW * c - halfL * s);    val y3 = cy + (-halfW * s + halfL * c)
        val z0 = 0.04f
        val z1 = height
        // Bottom rectangle (4 edges)
        pushLine3D(x0, y0, z0, x1, y1, z0, r, g, b, a)
        pushLine3D(x1, y1, z0, x2, y2, z0, r, g, b, a)
        pushLine3D(x2, y2, z0, x3, y3, z0, r, g, b, a)
        pushLine3D(x3, y3, z0, x0, y0, z0, r, g, b, a)
        // Top rectangle (4 edges)
        pushLine3D(x0, y0, z1, x1, y1, z1, r, g, b, a)
        pushLine3D(x1, y1, z1, x2, y2, z1, r, g, b, a)
        pushLine3D(x2, y2, z1, x3, y3, z1, r, g, b, a)
        pushLine3D(x3, y3, z1, x0, y0, z1, r, g, b, a)
        // Vertical pillars (4 edges)
        pushLine3D(x0, y0, z0, x0, y0, z1, r, g, b, a)
        pushLine3D(x1, y1, z0, x1, y1, z1, r, g, b, a)
        pushLine3D(x2, y2, z0, x2, y2, z1, r, g, b, a)
        pushLine3D(x3, y3, z0, x3, y3, z1, r, g, b, a)
    }

    private fun pushGroundHex3D(
        cx: Float, cy: Float, z: Float, radius: Float,
        r: Float, g: Float, b: Float, a: Float
    ) {
        for (i in 0 until HEX_SEGMENTS) {
            pushTriangle3D(
                cx, cy, z,
                cx + HEX_COS[i] * radius, cy + HEX_SIN[i] * radius, z,
                cx + HEX_COS[i + 1] * radius, cy + HEX_SIN[i + 1] * radius, z,
                r, g, b, a
            )
        }
    }

    private fun pushGroundHexOutline3D(
        cx: Float, cy: Float, z: Float, radius: Float,
        r: Float, g: Float, b: Float, a: Float
    ) {
        for (i in 0 until HEX_SEGMENTS) {
            pushLine3D(
                cx + HEX_COS[i] * radius, cy + HEX_SIN[i] * radius, z,
                cx + HEX_COS[i + 1] * radius, cy + HEX_SIN[i + 1] * radius, z,
                r, g, b, a
            )
        }
    }

    private fun pushThickSegment2D(
        x0: Float, y0: Float,
        x1: Float, y1: Float,
        halfWidthPx: Float,
        r: Float, g: Float, b: Float, a: Float
    ) {
        val dx = x1 - x0
        val dy = y1 - y0
        val len = hypot(dx, dy)
        if (len < 1e-4f) return
        val nx = (-dy / len) * halfWidthPx
        val ny = (dx / len) * halfWidthPx
        val ax = x0 + nx; val ay = y0 + ny
        val bx = x0 - nx; val by = y0 - ny
        val cx = x1 + nx; val cy = y1 + ny
        val dxp = x1 - nx; val dyp = y1 - ny
        pushTriangle2D(ax, ay, bx, by, cx, cy, r, g, b, a)
        pushTriangle2D(bx, by, dxp, dyp, cx, cy, r, g, b, a)
    }

    private fun pushDisc2D(
        cx: Float, cy: Float,
        radiusPx: Float,
        r: Float, g: Float, b: Float, a: Float
    ) {
        for (i in 0 until HEX_SEGMENTS) {
            pushTriangle2D(
                cx, cy,
                cx + HEX_COS[i] * radiusPx, cy + HEX_SIN[i] * radiusPx,
                cx + HEX_COS[i + 1] * radiusPx, cy + HEX_SIN[i + 1] * radiusPx,
                r, g, b, a
            )
        }
    }

    private fun pushCenteredText(
        text: CharSequence,
        centerX: Float,
        baselineY: Float,
        textSizePx: Float,
        atlas: BevGlyphAtlasMetrics,
        r: Float, g: Float, b: Float, a: Float
    ) {
        val len = text.length
        if (len == 0) return
        val scale = atlas.scaleForTextSize(textSizePx)
        val totalWidth = atlas.measureWidth(text, textSizePx)
        val cellScreenSize = atlas.cellPx * scale
        val topY = baselineY - atlas.baselineInCellPx * scale
        val bottomY = topY + cellScreenSize
        val halfCell = cellScreenSize * 0.5f

        var cursorX = centerX - totalWidth * 0.5f
        for (i in 0 until len) {
            val gIdx = BevGlyphAtlasMetrics.indexForChar(text[i])
            val adv = atlas.advancePx(gIdx, scale)
            val glyphCenterX = cursorX + adv * 0.5f
            val leftX = glyphCenterX - halfCell
            val rightX = glyphCenterX + halfCell
            val u0 = atlas.u0(gIdx)
            val v0 = atlas.v0(gIdx)
            val u1 = atlas.u1(gIdx)
            val v1 = atlas.v1(gIdx)

            textPool.put8(leftX, topY, u0, v0, r, g, b, a)
            textPool.put8(leftX, bottomY, u0, v1, r, g, b, a)
            textPool.put8(rightX, topY, u1, v0, r, g, b, a)
            textPool.put8(leftX, bottomY, u0, v1, r, g, b, a)
            textPool.put8(rightX, bottomY, u1, v1, r, g, b, a)
            textPool.put8(rightX, topY, u1, v0, r, g, b, a)

            cursorX += adv
        }
    }

    private fun appendOneDecimal(sb: StringBuilder, value: Float) {
        val scaled = (value * 10f).roundToInt()
        if (scaled < 0) sb.append('-')
        val absScaled = abs(scaled)
        sb.append(absScaled / 10).append('.').append(absScaled % 10)
    }
}
