package com.bajajauto.roadsense.chart

import com.bajajauto.roadsense.gnss.GnssFix
import com.bajajauto.roadsense.imu.ImuTelemetryState
import com.bajajauto.roadsense.models.RadarFrame
import kotlin.math.abs

/**
 * Functional grouping for signals in the vSignalyzer-style CHART sidebar.
 */
enum class ChartSignalCategory(val title: String, val shortTag: String) {
    ADAS_LEAD("ADAS / Lead Target", "ADAS"),
    EGO_CAN("Ego Vehicle CAN", "CAN"),
    TRACKER_DSP("Tracker & DSP", "DSP"),
    PHONE_IMU("Phone IMU", "IMU"),
    GNSS("GNSS", "GNSS")
}

/**
 * Plot arrangement mode matching Vector vSignalyzer multi-signal layouts.
 */
enum class ChartLayoutMode(val label: String) {
    /** Auto-groups signals sharing the same physical unit into shared-axis lanes (default). */
    GROUPED_BY_UNIT("UNIT"),
    /** Dedicates one synchronized horizontal strip per selected signal. */
    STACKED("STACK"),
    /** Overlays all selected signals onto a single canvas (physical if same unit, normalized % otherwise). */
    OVERLAY("OVER")
}

/**
 * Vertical axis scaling mode.
 */
enum class ChartYScaleMode(val label: String) {
    /** Dynamically fits visible samples with 10% headroom. */
    AUTO("AUTO"),
    /** Uses each signal's engineering default bounds. */
    FIXED("FIX"),
    /** User-adjusted vertical pinch zoom; reset via AUTO / FIX / FIT. */
    MANUAL("MAN")
}

/**
 * Complete catalog of live 20 Hz signals available in RoadSense's CHART card.
 *
 * Colors are chosen from a high-contrast oscilloscope palette legible on dark `#0A0E14` backgrounds.
 */
enum class ChartSignal(
    val category: ChartSignalCategory,
    val displayName: String,
    val shortName: String,
    val unit: String,
    val colorArgb: Int,
    val defaultMin: Float,
    val defaultMax: Float,
    val isStepSignal: Boolean = false,
    val decimals: Int = 1
) {
    // --- ADAS / Lead Target (TLV 6 + In-Path Derived) ---
    ACC_RANGE_Y(
        category = ChartSignalCategory.ADAS_LEAD,
        displayName = "ACC Lead Range (Y)",
        shortName = "ACC Y",
        unit = "m",
        colorArgb = 0xFF00E5FF.toInt(), // Cyan
        defaultMin = 0f,
        defaultMax = 120f,
        decimals = 1
    ),
    ACC_LAT_X(
        category = ChartSignalCategory.ADAS_LEAD,
        displayName = "ACC Lead Lat (X)",
        shortName = "ACC X",
        unit = "m",
        colorArgb = 0xFF80D8FF.toInt(), // Light Cyan
        defaultMin = -12f,
        defaultMax = 12f,
        decimals = 2
    ),
    ACC_REL_VY(
        category = ChartSignalCategory.ADAS_LEAD,
        displayName = "ACC Lead RelVel (Vy)",
        shortName = "ACC Vy",
        unit = "m/s",
        colorArgb = 0xFFFFAB40.toInt(), // Amber
        defaultMin = -25f,
        defaultMax = 25f,
        decimals = 2
    ),
    ACC_TTI(
        category = ChartSignalCategory.ADAS_LEAD,
        displayName = "ACC TTI",
        shortName = "ACC TTI",
        unit = "s",
        colorArgb = 0xFFFFD740.toInt(), // Yellow
        defaultMin = 0f,
        defaultMax = 10f,
        decimals = 2
    ),
    ACC_VSAFE(
        category = ChartSignalCategory.ADAS_LEAD,
        displayName = "ACC Safe Speed",
        shortName = "ACC Vsafe",
        unit = "km/h",
        colorArgb = 0xFF69F0AE.toInt(), // Mint Green
        defaultMin = 0f,
        defaultMax = 120f,
        decimals = 1
    ),
    ADAS_FSM(
        category = ChartSignalCategory.ADAS_LEAD,
        displayName = "ADAS FSM State",
        shortName = "ADAS FSM",
        unit = "state",
        colorArgb = 0xFFE040FB.toInt(), // Purple Accent
        defaultMin = 0f,
        defaultMax = 3f,
        isStepSignal = true,
        decimals = 0
    ),
    FCW_STAGE(
        category = ChartSignalCategory.ADAS_LEAD,
        displayName = "FCW Alert Stage",
        shortName = "FCW Stg",
        unit = "stage",
        colorArgb = 0xFFFF5252.toInt(), // Red
        defaultMin = 0f,
        defaultMax = 2f,
        isStepSignal = true,
        decimals = 0
    ),
    FCW_TTC(
        category = ChartSignalCategory.ADAS_LEAD,
        displayName = "FCW TTC",
        shortName = "FCW TTC",
        unit = "s",
        colorArgb = 0xFFFF6E40.toInt(), // Deep Orange
        defaultMin = 0f,
        defaultMax = 10f,
        decimals = 2
    ),
    BSD_LEVEL(
        category = ChartSignalCategory.ADAS_LEAD,
        displayName = "BSD Warning Level",
        shortName = "BSD Lvl",
        unit = "lvl",
        colorArgb = 0xFFFF4081.toInt(), // Pink
        defaultMin = 0f,
        defaultMax = 2f,
        isStepSignal = true,
        decimals = 0
    ),
    INPATH_Y(
        category = ChartSignalCategory.ADAS_LEAD,
        displayName = "Closest In-Path Y",
        shortName = "InPath Y",
        unit = "m",
        colorArgb = 0xFF18FFFF.toInt(), // Bright Aqua
        defaultMin = 0f,
        defaultMax = 120f,
        decimals = 1
    ),
    INPATH_VY(
        category = ChartSignalCategory.ADAS_LEAD,
        displayName = "Closest In-Path Vy",
        shortName = "InPath Vy",
        unit = "m/s",
        colorArgb = 0xFFFF9100.toInt(), // Orange
        defaultMin = -25f,
        defaultMax = 25f,
        decimals = 2
    ),

    // --- Ego Vehicle CAN (TLV 5) ---
    CAN_SPEED(
        category = ChartSignalCategory.EGO_CAN,
        displayName = "CAN Ego Speed",
        shortName = "CAN Spd",
        unit = "km/h",
        colorArgb = 0xFF4CAF50.toInt(), // Vivid Green
        defaultMin = 0f,
        defaultMax = 120f,
        decimals = 1
    ),
    CAN_YAWRATE(
        category = ChartSignalCategory.EGO_CAN,
        displayName = "CAN Yaw Rate",
        shortName = "CAN YawR",
        unit = "deg/s",
        colorArgb = 0xFF448AFF.toInt(), // Blue
        defaultMin = -60f,
        defaultMax = 60f,
        decimals = 1
    ),
    CAN_AX(
        category = ChartSignalCategory.EGO_CAN,
        displayName = "CAN Long. Accel",
        shortName = "CAN Ax",
        unit = "m/s²",
        colorArgb = 0xFFB2FF59.toInt(), // Lime
        defaultMin = -8f,
        defaultMax = 8f,
        decimals = 2
    ),
    CAN_AY(
        category = ChartSignalCategory.EGO_CAN,
        displayName = "CAN Lat. Accel",
        shortName = "CAN Ay",
        unit = "m/s²",
        colorArgb = 0xFF64FFDA.toInt(), // Teal
        defaultMin = -8f,
        defaultMax = 8f,
        decimals = 2
    ),
    CAN_TORQUE(
        category = ChartSignalCategory.EGO_CAN,
        displayName = "Motor Torque",
        shortName = "Torque",
        unit = "Nm",
        colorArgb = 0xFFFFD180.toInt(), // Light Orange
        defaultMin = -40f,
        defaultMax = 120f,
        decimals = 1
    ),
    CAN_GRADE(
        category = ChartSignalCategory.EGO_CAN,
        displayName = "Road Grade",
        shortName = "Grade",
        unit = "deg",
        colorArgb = 0xFFCE93D8.toInt(), // Lavender
        defaultMin = -15f,
        defaultMax = 15f,
        decimals = 1
    ),
    CAN_BRAKE(
        category = ChartSignalCategory.EGO_CAN,
        displayName = "Brake Status",
        shortName = "Brake",
        unit = "0/1",
        colorArgb = 0xFFFF1744.toInt(), // Crimson
        defaultMin = 0f,
        defaultMax = 1f,
        isStepSignal = true,
        decimals = 0
    ),
    CAN_ACCEL_PEDAL(
        category = ChartSignalCategory.EGO_CAN,
        displayName = "Accel Pedal",
        shortName = "AppPct",
        unit = "%",
        colorArgb = 0xFFFFEA00.toInt(), // Vivid Yellow
        defaultMin = 0f,
        defaultMax = 100f,
        decimals = 0
    ),

    // --- Radar Tracker & DSP (TLV 4 + Scene Stats) ---
    EKF_SPEED(
        category = ChartSignalCategory.TRACKER_DSP,
        displayName = "EKF Ego Speed",
        shortName = "EKF Spd",
        unit = "km/h",
        colorArgb = 0xFF29B6F6.toInt(), // Sky Blue
        defaultMin = 0f,
        defaultMax = 120f,
        decimals = 1
    ),
    EKF_YAWRATE(
        category = ChartSignalCategory.TRACKER_DSP,
        displayName = "EKF Yaw Rate",
        shortName = "EKF YawR",
        unit = "deg/s",
        colorArgb = 0xFF7C4DFF.toInt(), // Deep Purple
        defaultMin = -60f,
        defaultMax = 60f,
        decimals = 1
    ),
    EKF_AY(
        category = ChartSignalCategory.TRACKER_DSP,
        displayName = "EKF Long. Accel",
        shortName = "EKF Ay",
        unit = "m/s²",
        colorArgb = 0xFF40C4FF.toInt(), // Light Blue
        defaultMin = -8f,
        defaultMax = 8f,
        decimals = 2
    ),
    IIR_SPEED(
        category = ChartSignalCategory.TRACKER_DSP,
        displayName = "IIR Ego Speed",
        shortName = "IIR Spd",
        unit = "km/h",
        colorArgb = 0xFF26A69A.toInt(), // Teal 400
        defaultMin = 0f,
        defaultMax = 120f,
        decimals = 1
    ),
    DSP_TIME_MS(
        category = ChartSignalCategory.TRACKER_DSP,
        displayName = "Tracker DSP Time",
        shortName = "DSP ms",
        unit = "ms",
        colorArgb = 0xFFFFEE58.toInt(), // Bright Yellow
        defaultMin = 0f,
        defaultMax = 50f,
        decimals = 2
    ),
    RANSAC_INLIERS(
        category = ChartSignalCategory.TRACKER_DSP,
        displayName = "RANSAC Inliers",
        shortName = "Inliers",
        unit = "cnt",
        colorArgb = 0xFF9CCC65.toInt(), // Light Green
        defaultMin = 0f,
        defaultMax = 150f,
        decimals = 0
    ),
    POINTS_CNT(
        category = ChartSignalCategory.TRACKER_DSP,
        displayName = "Raw Points Count",
        shortName = "Pts",
        unit = "cnt",
        colorArgb = 0xFF4DD0E1.toInt(), // Cyan 300
        defaultMin = 0f,
        defaultMax = 250f,
        decimals = 0
    ),
    TRACKS_CNT(
        category = ChartSignalCategory.TRACKER_DSP,
        displayName = "Active Tracks",
        shortName = "Tracks",
        unit = "cnt",
        colorArgb = 0xFFFFA726.toInt(), // Orange 400
        defaultMin = 0f,
        defaultMax = 32f,
        decimals = 0
    ),
    MOTION_STATE(
        category = ChartSignalCategory.TRACKER_DSP,
        displayName = "Motion State",
        shortName = "MotState",
        unit = "state",
        colorArgb = 0xFFBA68C8.toInt(), // Purple 300
        defaultMin = -2f,
        defaultMax = 2f,
        isStepSignal = true,
        decimals = 0
    ),

    // --- Phone IMU ---
    IMU_GYRO_Z(
        category = ChartSignalCategory.PHONE_IMU,
        displayName = "Phone Gyro Z (Yaw)",
        shortName = "Gyro Z",
        unit = "deg/s",
        colorArgb = 0xFFFF80AB.toInt(), // Pink A100
        defaultMin = -60f,
        defaultMax = 60f,
        decimals = 1
    ),
    IMU_LIN_AX(
        category = ChartSignalCategory.PHONE_IMU,
        displayName = "Phone LinAccel X",
        shortName = "LinAx",
        unit = "m/s²",
        colorArgb = 0xFFEA80FC.toInt(), // Purple A100
        defaultMin = -8f,
        defaultMax = 8f,
        decimals = 2
    ),
    IMU_LIN_AY(
        category = ChartSignalCategory.PHONE_IMU,
        displayName = "Phone LinAccel Y",
        shortName = "LinAy",
        unit = "m/s²",
        colorArgb = 0xFF8C9EFF.toInt(), // Indigo A100
        defaultMin = -8f,
        defaultMax = 8f,
        decimals = 2
    ),
    IMU_PITCH(
        category = ChartSignalCategory.PHONE_IMU,
        displayName = "Phone Pitch",
        shortName = "Pitch",
        unit = "deg",
        colorArgb = 0xFFA7FFEB.toInt(), // Teal A100
        defaultMin = -30f,
        defaultMax = 30f,
        decimals = 1
    ),
    IMU_ROLL(
        category = ChartSignalCategory.PHONE_IMU,
        displayName = "Phone Roll",
        shortName = "Roll",
        unit = "deg",
        colorArgb = 0xFFCCFF90.toInt(), // Light Green A100
        defaultMin = -30f,
        defaultMax = 30f,
        decimals = 1
    ),

    // --- GNSS ---
    GNSS_SPEED(
        category = ChartSignalCategory.GNSS,
        displayName = "GNSS Speed",
        shortName = "GPS Spd",
        unit = "km/h",
        colorArgb = 0xFFFFCA28.toInt(), // Amber 400
        defaultMin = 0f,
        defaultMax = 120f,
        decimals = 1
    ),
    GNSS_ACC(
        category = ChartSignalCategory.GNSS,
        displayName = "GNSS Accuracy",
        shortName = "GPS Acc",
        unit = "m",
        colorArgb = 0xFFBCAAA4.toInt(), // Warm Gray
        defaultMin = 0f,
        defaultMax = 30f,
        decimals = 1
    );

    companion object {
        val ALL: List<ChartSignal> = entries
        val COUNT: Int = entries.size

        fun fromNameOrNull(name: String): ChartSignal? =
            entries.firstOrNull { it.name == name }
    }
}

/**
 * 1-tap vSignalyzer engineering workspace presets.
 */
enum class ChartPreset(
    val label: String,
    val signals: List<ChartSignal>
) {
    ACC(
        label = "ACC",
        signals = listOf(
            ChartSignal.CAN_SPEED,
            ChartSignal.ACC_RANGE_Y,
            ChartSignal.ACC_REL_VY,
            ChartSignal.ACC_TTI
        )
    ),
    FCW(
        label = "FCW",
        signals = listOf(
            ChartSignal.INPATH_Y,
            ChartSignal.INPATH_VY,
            ChartSignal.FCW_TTC,
            ChartSignal.FCW_STAGE
        )
    ),
    SYNC(
        label = "Sync",
        signals = listOf(
            ChartSignal.CAN_SPEED,
            ChartSignal.EKF_SPEED,
            ChartSignal.GNSS_SPEED,
            ChartSignal.CAN_YAWRATE,
            ChartSignal.IMU_GYRO_Z
        )
    ),
    DSP(
        label = "DSP",
        signals = listOf(
            ChartSignal.DSP_TIME_MS,
            ChartSignal.RANSAC_INLIERS,
            ChartSignal.POINTS_CNT,
            ChartSignal.TRACKS_CNT
        )
    )
}

/**
 * Zero-allocation live signal extractor.
 * Populates [outValues] (must have size >= [ChartSignal.COUNT]) with the latest snapshot values,
 * using [Float.NaN] whenever a sensor or TLV payload is unavailable.
 */
object ChartSignalExtractor {

    private const val RAD_TO_DEG = 57.2957795f
    private const val MPS_TO_KMPH = 3.6f
    private const val MAX_VALID_TTC_SEC = 15f
    private const val INPATH_HALF_WIDTH_M = 2.2f

    fun extractInto(
        outValues: FloatArray,
        frame: RadarFrame?,
        imu: ImuTelemetryState?,
        gnss: GnssFix?
    ) {
        require(outValues.size >= ChartSignal.COUNT) {
            "outValues length (${outValues.size}) < ChartSignal.COUNT (${ChartSignal.COUNT})"
        }
        outValues.fill(Float.NaN)

        if (frame != null) {
            // Scene counts
            outValues[ChartSignal.POINTS_CNT.ordinal] = frame.points.size.toFloat()
            outValues[ChartSignal.TRACKS_CNT.ordinal] = frame.tracks.size.toFloat()

            // Closest in-path track (works even when ACC/FCW CAN outputs are IDLE)
            var bestY = Float.POSITIVE_INFINITY
            var bestVy = Float.NaN
            val tracks = frame.tracks
            for (i in tracks.indices) {
                val t = tracks[i]
                if (t.y > 0.5f && abs(t.x) <= INPATH_HALF_WIDTH_M && t.state != 0 && t.state != 5) {
                    if (t.y < bestY) {
                        bestY = t.y
                        bestVy = t.vy
                    }
                }
            }
            if (bestY.isFinite()) {
                outValues[ChartSignal.INPATH_Y.ordinal] = bestY
                outValues[ChartSignal.INPATH_VY.ordinal] = sanitizeFinite(bestVy)
            }

            // TLV 6: ADAS CAN outputs (ACC / FCW / BSD)
            val canOut = frame.canOutputs
            if (canOut != null) {
                val acc = canOut.acc
                outValues[ChartSignal.ACC_RANGE_Y.ordinal] = sanitizeFinite(acc.targetY)
                outValues[ChartSignal.ACC_LAT_X.ordinal] = sanitizeFinite(acc.targetX)
                outValues[ChartSignal.ACC_REL_VY.ordinal] = sanitizeFinite(acc.targetVy)
                outValues[ChartSignal.ACC_TTI.ordinal] = sanitizeTtc(acc.ttiSec)
                outValues[ChartSignal.ACC_VSAFE.ordinal] = sanitizeFinite(acc.vSafeMps * MPS_TO_KMPH)
                outValues[ChartSignal.ADAS_FSM.ordinal] = acc.adasFsmState.toFloat()

                val fcw = canOut.fcw
                outValues[ChartSignal.FCW_STAGE.ordinal] = fcw.stage.toFloat()
                outValues[ChartSignal.FCW_TTC.ordinal] = sanitizeTtc(fcw.ttcSec)

                val bsd = canOut.bsd
                outValues[ChartSignal.BSD_LEVEL.ordinal] = bsd.warningLevel.toFloat()
            }

            // TLV 5: Ego Vehicle CAN inputs
            val canIn = frame.canInputs
            if (canIn != null) {
                outValues[ChartSignal.CAN_SPEED.ordinal] = sanitizeFinite(canIn.speedKmph)
                outValues[ChartSignal.CAN_YAWRATE.ordinal] = sanitizeFinite(canIn.yawRateRadps * RAD_TO_DEG)
                outValues[ChartSignal.CAN_AX.ordinal] = sanitizeFinite(canIn.accelXMps2)
                outValues[ChartSignal.CAN_AY.ordinal] = sanitizeFinite(canIn.accelYMps2)
                outValues[ChartSignal.CAN_TORQUE.ordinal] = sanitizeFinite(canIn.motorTorqueNm)
                outValues[ChartSignal.CAN_GRADE.ordinal] = sanitizeFinite(canIn.roadGradeDeg)
                outValues[ChartSignal.CAN_BRAKE.ordinal] = canIn.brakeStatus.toFloat()
                outValues[ChartSignal.CAN_ACCEL_PEDAL.ordinal] = canIn.accelPedalPct.toFloat()
            }

            // TLV 4: Tracker & DSP diagnostics
            val diag = frame.diagnostics
            if (diag != null) {
                outValues[ChartSignal.EKF_SPEED.ordinal] = sanitizeFinite(diag.egoEkfVy * MPS_TO_KMPH)
                outValues[ChartSignal.EKF_YAWRATE.ordinal] = sanitizeFinite(diag.egoEkfYawRate * RAD_TO_DEG)
                outValues[ChartSignal.EKF_AY.ordinal] = sanitizeFinite(diag.egoEkfAy)
                outValues[ChartSignal.IIR_SPEED.ordinal] = sanitizeFinite(diag.filteredVyIir * MPS_TO_KMPH)
                outValues[ChartSignal.DSP_TIME_MS.ordinal] = diag.trackerProcTimeUs / 1000f
                outValues[ChartSignal.RANSAC_INLIERS.ordinal] = diag.numInliers.toFloat()
                outValues[ChartSignal.MOTION_STATE.ordinal] = diag.motionState.toFloat()
            }
        }

        // Phone IMU (only populate when actively updated)
        if (imu != null && (imu.isMonitoring || imu.lastUpdateMonoNs > 0L)) {
            if (imu.gyroRates.size >= 3) {
                outValues[ChartSignal.IMU_GYRO_Z.ordinal] = sanitizeFinite(imu.gyroRates[2])
            }
            if (imu.linearAccel.size >= 2) {
                outValues[ChartSignal.IMU_LIN_AX.ordinal] = sanitizeFinite(imu.linearAccel[0])
                outValues[ChartSignal.IMU_LIN_AY.ordinal] = sanitizeFinite(imu.linearAccel[1])
            }
            outValues[ChartSignal.IMU_PITCH.ordinal] = sanitizeFinite(imu.pitchDeg)
            outValues[ChartSignal.IMU_ROLL.ordinal] = sanitizeFinite(imu.rollDeg)
        }

        // GNSS
        if (gnss != null) {
            outValues[ChartSignal.GNSS_SPEED.ordinal] = sanitizeFinite(gnss.speedKmh)
            outValues[ChartSignal.GNSS_ACC.ordinal] = sanitizeFinite(gnss.accuracyMeters)
        }
    }

    private fun sanitizeFinite(value: Float): Float =
        if (value.isFinite()) value else Float.NaN

    private fun sanitizeTtc(value: Float): Float =
        if (value.isFinite() && value >= 0f && value <= MAX_VALID_TTC_SEC) value else Float.NaN
}
