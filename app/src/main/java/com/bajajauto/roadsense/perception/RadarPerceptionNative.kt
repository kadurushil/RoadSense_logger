package com.bajajauto.roadsense.perception

import com.bajajauto.roadsense.models.RadarFrame
import com.bajajauto.roadsense.models.RadarTrack
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Zero-GC JNI wrapper around the shared C++17 `libradar_perception.so` core (Plan #134).
 *
 * Owns pre-allocated primitive scratch arrays so processing a 20 Hz frame incurs minimal heap churn
 * and < 10 µs JNI overhead. Safe on JVM host unit tests (gracefully reports [isNativeAvailable] = false).
 */
class RadarPerceptionNative(profileFloats: FloatArray? = null) : AutoCloseable {

    companion object {
        const val MAX_POINTS = 1024
        const val MAX_TRACKS = 128
        const val TRACK_STRIDE = 18
        const val MAX_STRUCTURES = 64
        const val STRUCT_STRIDE = 10
        const val MAX_OCC_CELLS = 2048
        const val CELL_STRIDE = 4
        const val CORRIDOR_FLOATS = 60 * 3
        const val META_FLOATS = 15

        val isNativeAvailable: Boolean = try {
            System.loadLibrary("radar_perception")
            true
        } catch (_: UnsatisfiedLinkError) {
            false
        } catch (_: Throwable) {
            false
        }

        @JvmStatic
        private external fun nativeApiVersion(): Int

        @JvmStatic
        private external fun nativeCreate(profileFloats: FloatArray?): Long

        @JvmStatic
        private external fun nativeReset(handlePtr: Long)

        @JvmStatic
        private external fun nativeDestroy(handlePtr: Long)

        @JvmStatic
        private external fun nativeProcessFrame(
            handlePtr: Long,
            numPoints: Int,
            inX: FloatArray,
            inY: FloatArray,
            inZ: FloatArray,
            inVr: FloatArray,
            inSnr: FloatArray,
            dtS: Float,
            canValid: Int,
            canSpeedMps: Float,
            canYawRadps: Float,
            canImuStuck: Int,
            phoneYawRadps: Float,
            phoneGyroNormRadps: Float,
            gnssSpeedMps: Float,
            wheelSpeedMps: Float,
            wantDogmaCells: Boolean,
            outTracksFlat: FloatArray,
            maxTracks: Int,
            outStructsFlat: FloatArray,
            maxStructs: Int,
            outCellsFlat: FloatArray,
            maxCells: Int,
            outCorridorFlat: FloatArray,
            outMetaFlat: FloatArray
        ): Int
    }

    private var handle: Long = if (isNativeAvailable) nativeCreate(profileFloats) else 0L

    // Pre-allocated single-thread scratch arrays (owned exclusively by RadarPerceptionWorker thread)
    private val inX = FloatArray(MAX_POINTS)
    private val inY = FloatArray(MAX_POINTS)
    private val inZ = FloatArray(MAX_POINTS)
    private val inVr = FloatArray(MAX_POINTS)
    private val inSnr = FloatArray(MAX_POINTS)

    private val outTracksFlat = FloatArray(MAX_TRACKS * TRACK_STRIDE)
    private val outStructsFlat = FloatArray(MAX_STRUCTURES * STRUCT_STRIDE)
    private val outCellsFlat = FloatArray(MAX_OCC_CELLS * CELL_STRIDE)
    private val outCorridorFlat = FloatArray(CORRIDOR_FLOATS)
    private val outMetaFlat = FloatArray(META_FLOATS)

    val isReady: Boolean
        get() = handle != 0L

    fun apiVersion(): Int = if (isNativeAvailable) nativeApiVersion() else 0

    fun reset() {
        val h = handle
        if (h != 0L) nativeReset(h)
    }

    fun processFrame(
        frame: RadarFrame,
        dtS: Float,
        phoneYawRadps: Float,
        phoneGyroNormRadps: Float,
        gnssSpeedMps: Float,
        wantDogmaCells: Boolean
    ): CustomPerceptionSnapshot? {
        val h = handle
        if (h == 0L) return null

        val pts = frame.points
        val n = min(pts.size, MAX_POINTS)
        for (i in 0 until n) {
            val pt = pts[i]
            inX[i] = pt.x
            inY[i] = pt.y
            inZ[i] = pt.z
            inVr[i] = pt.doppler
            inSnr[i] = pt.snrDb
        }

        val can = frame.canInputs
        val canValid = if (can != null && can.isVcuCanValid) 1 else 0
        val canSpeedMps = if (can != null && can.isVcuCanValid) can.speedKmph / 3.6f else Float.NaN
        val canYawRadps = if (can != null && can.isVcuCanValid) can.yawRateRadps else Float.NaN
        val canImuStuck = if (can != null && can.imuStuckFlag) 1 else 0

        val rc = nativeProcessFrame(
            handlePtr = h,
            numPoints = n,
            inX = inX,
            inY = inY,
            inZ = inZ,
            inVr = inVr,
            inSnr = inSnr,
            dtS = dtS,
            canValid = canValid,
            canSpeedMps = canSpeedMps,
            canYawRadps = canYawRadps,
            canImuStuck = canImuStuck,
            phoneYawRadps = phoneYawRadps,
            phoneGyroNormRadps = phoneGyroNormRadps,
            gnssSpeedMps = gnssSpeedMps,
            wheelSpeedMps = Float.NaN,
            wantDogmaCells = wantDogmaCells,
            outTracksFlat = outTracksFlat,
            maxTracks = MAX_TRACKS,
            outStructsFlat = outStructsFlat,
            maxStructs = MAX_STRUCTURES,
            outCellsFlat = outCellsFlat,
            maxCells = MAX_OCC_CELLS,
            outCorridorFlat = outCorridorFlat,
            outMetaFlat = outMetaFlat
        )
        if (rc != 0) return null

        val numTracks = outMetaFlat[0].roundToInt().coerceIn(0, MAX_TRACKS)
        val numCells = outMetaFlat[1].roundToInt().coerceIn(0, MAX_OCC_CELLS)
        val numStructs = outMetaFlat[10].roundToInt().coerceIn(0, MAX_STRUCTURES)

        val tracks = ArrayList<RadarTrack>(numTracks)
        val classHints = IntArray(numTracks)
        val trackZs = FloatArray(numTracks)
        val semanticSources = IntArray(numTracks)
        val adasZones = IntArray(numTracks)
        val classConfs = IntArray(numTracks)
        for (i in 0 until numTracks) {
            val off = i * TRACK_STRIDE
            val major = outTracksFlat[off + 5]
            val minor = outTracksFlat[off + 6]
            classHints[i] = outTracksFlat[off + 13].roundToInt()
            trackZs[i] = outTracksFlat[off + 14]
            semanticSources[i] = outTracksFlat[off + 15].roundToInt()
            adasZones[i] = outTracksFlat[off + 16].roundToInt()
            classConfs[i] = outTracksFlat[off + 17].roundToInt().coerceIn(0, 100)
            tracks.add(
                RadarTrack(
                    tid = outTracksFlat[off + 0].roundToInt(),
                    x = outTracksFlat[off + 1],
                    y = outTracksFlat[off + 2],
                    vx = outTracksFlat[off + 3],
                    vy = outTracksFlat[off + 4],
                    xSize = minor,
                    ySize = major,
                    majorSize = major,
                    minorSize = minor,
                    orientationDeg = outTracksFlat[off + 7],
                    state = outTracksFlat[off + 8].roundToInt(),
                    isStationary = outTracksFlat[off + 9] >= 0.5f,
                    confidencePct = outTracksFlat[off + 10].roundToInt().coerceIn(0, 100)
                )
            )
        }

        val structsCopy = if (numStructs > 0) {
            outStructsFlat.copyOf(numStructs * STRUCT_STRIDE)
        } else {
            FloatArray(0)
        }
        val cellsCopy = if (wantDogmaCells && numCells > 0) {
            outCellsFlat.copyOf(numCells * CELL_STRIDE)
        } else {
            FloatArray(0)
        }
        val corrCopy = if (wantDogmaCells) outCorridorFlat.copyOf() else FloatArray(0)

        return CustomPerceptionSnapshot(
            frameSeq = frame.header.frameNumber,
            monoNs = frame.rawPacket.hostTimestampNs,
            tracks = tracks,
            occupiedCellsFlat = cellsCopy,
            occupiedCellCount = if (wantDogmaCells) numCells else 0,
            corridorFlat = corrCopy,
            procTimeUs = outMetaFlat[2],
            egoVxMps = outMetaFlat[3],
            egoVyMps = outMetaFlat[4],
            egoYawRateRadps = outMetaFlat[5],
            isStandstill = outMetaFlat[6] >= 0.5f,
            sourceTier = outMetaFlat[7].roundToInt(),
            leftWallMeanOffM = outMetaFlat[8],
            rightWallMeanOffM = outMetaFlat[9],
            structuresFlat = structsCopy,
            structureCount = numStructs,
            deltaXM = outMetaFlat[11],
            deltaYM = outMetaFlat[12],
            deltaYawRad = outMetaFlat[13],
            ransacInlierRatio = outMetaFlat[14],
            trackClassHints = classHints,
            trackAdasZones = adasZones,
            trackSemanticSources = semanticSources,
            trackZs = trackZs,
            trackClassConfidences = classConfs
        )
    }

    override fun close() {
        val h = handle
        handle = 0L
        if (h != 0L) {
            nativeDestroy(h)
        }
    }
}
