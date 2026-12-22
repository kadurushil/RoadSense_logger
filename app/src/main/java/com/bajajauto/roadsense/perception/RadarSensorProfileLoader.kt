package com.bajajauto.roadsense.perception

import android.content.Context
import org.json.JSONObject
import kotlin.math.max
import kotlin.math.min

/**
 * Loads `assets/radar_sensor_profile.json` and packs it into the exact flat float array
 * expected by `jni_bridge.cpp::unpack_profile_array` (mirroring `tools/radar_perception_core/profile.py`).
 */
object RadarSensorProfileLoader {

    const val ASSET_PATH = "radar_sensor_profile.json"
    private const val MAX_LUT_LEN = 32

    private val DEFAULT_AZ_GRID = floatArrayOf(
        -60f, -55f, -50f, -45f, -40f, -35f, -30f, -25f, -20f, -15f, -10f, -5f,
        0f, 5f, 10f, 15f, 20f, 25f, 30f, 35f, 40f, 45f, 50f, 55f, 60f
    )
    private val DEFAULT_GAIN_LUT = floatArrayOf(
        -4.564f, -10.648f, -10.902f, -10.276f, -9.099f, -9.336f, -10.251f, -10.349f,
        -9.011f, -6.697f, -2.439f, 0.000f, 0.000f, -0.243f, -0.467f, -1.898f,
        -3.146f, -4.955f, -7.659f, -8.258f, -8.868f, -9.595f, -10.068f, -10.484f, -5.721f
    )

    fun loadFromAssets(context: Context): FloatArray {
        return try {
            val jsonText = context.assets.open(ASSET_PATH).bufferedReader().use { it.readText() }
            parseProfileJson(jsonText)
        } catch (_: Throwable) {
            defaultProfileFloats()
        }
    }

    fun defaultProfileFloats(): FloatArray = packProfile(
        sigmaR = 0.22f,
        sigmaThetaDeg = 1.15f,
        sigmaVr = 0.363f,
        staticDopplerFloor = 0.62f,
        movingWorldVrGate = 0.80f,
        sigmaZ0 = 0.3463f,
        sigmaZPerM = 0.1254f,
        zReliableMaxRange = 12.0f,
        overheadZMin = 3.85f,
        groundZMax = 2.05f,
        cfarSnrRef = 21.8f,
        cfarSnrSlope = -4.35f,
        foliageExcessSnrMax = -2.5f,
        foliageSnrVarMin = 7.0f,
        foliageMicroDopplerMin = 0.25f,
        sidelobeDr = 0.80f,
        sidelobeDvr = 0.40f,
        sidelobeMinDaz = 8.0f,
        sidelobeMinDsnr = 10.5f,
        doubleBounceDr = 1.50f,
        doubleBounceDvr = 0.65f,
        doubleBounceMaxDaz = 6.0f,
        doubleBounceMinDsnr = 5.0f,
        wakeBehindMin = 1.0f,
        wakeBehindMax = 6.5f,
        wakeMaxDaz = 3.5f,
        wakeMinDsnr = 8.0f,
        mountX = 0.0f,
        mountY = 1.5f,
        zSign = -1.0f,
        azGrid = DEFAULT_AZ_GRID,
        gainLut = DEFAULT_GAIN_LUT
    )

    fun parseProfileJson(jsonText: String): FloatArray {
        val root = JSONObject(jsonText)
        val pn = root.optJSONObject("polar_noise_model") ?: JSONObject()
        val zt = root.optJSONObject("z_trust_model") ?: JSONObject()
        val ar = root.optJSONObject("antenna_rcs_model") ?: JSONObject()
        val mp = root.optJSONObject("multipath_gates") ?: JSONObject()

        val sigmaR = max(0.20f, pn.optDouble("sigma_r_m", 0.22).toFloat())
        val sigmaAz = max(0.90f, pn.optDouble("sigma_theta_deg_boresight", 1.15).toFloat())
        val sigmaVr = max(0.25f, pn.optDouble("sigma_vr_mps_floor", 0.363).toFloat())
        val staticFloor = pn.optDouble("static_doppler_99p5_mps", 0.62).toFloat().coerceIn(0.45f, 0.72f)
        val movingGate = pn.optDouble("moving_world_vr_static_gate_mps", 0.80).toFloat().coerceIn(0.55f, 1.05f)

        val sigmaZ0 = zt.optDouble("sigma_z0_m", 0.3463).toFloat()
        val sigmaZPerM = zt.optDouble("sigma_z_per_meter_range", 0.1254).toFloat()
        val zRelMax = zt.optDouble("reliable_max_range_m", 12.0).toFloat().coerceIn(10.0f, 20.0f)
        // Enforce >= 3.85 m so Z-up vehicles (+1.5..+3.1m) are never culled as overhead signs
        val overheadZMin = max(3.85f, zt.optDouble("overhead_z_min_m", 3.85).toFloat())
        val groundZMax = zt.optDouble("ground_z_max_m", 2.05).toFloat()
        val zSign = zt.optDouble("z_sign", -1.0).toFloat()

        val slope = ar.optDouble("empirical_snr_vs_log10r_slope_db_per_dec", -4.35).toFloat()
        val azArr = ar.optJSONArray("azimuth_grid_deg")
        val lutArr = ar.optJSONArray("two_way_gain_lut_db")
        val azGrid: FloatArray
        val gainLut: FloatArray
        if (azArr != null && lutArr != null && azArr.length() == lutArr.length() && azArr.length() in 2..MAX_LUT_LEN) {
            val n = azArr.length()
            azGrid = FloatArray(n) { azArr.optDouble(it, 0.0).toFloat() }
            gainLut = FloatArray(n) { min(0.0f, lutArr.optDouble(it, 0.0).toFloat()) }
        } else {
            azGrid = DEFAULT_AZ_GRID
            gainLut = DEFAULT_GAIN_LUT
        }

        return packProfile(
            sigmaR = sigmaR,
            sigmaThetaDeg = sigmaAz,
            sigmaVr = sigmaVr,
            staticDopplerFloor = staticFloor,
            movingWorldVrGate = movingGate,
            sigmaZ0 = sigmaZ0,
            sigmaZPerM = sigmaZPerM,
            zReliableMaxRange = zRelMax,
            overheadZMin = overheadZMin,
            groundZMax = groundZMax,
            cfarSnrRef = 21.8f,
            cfarSnrSlope = slope,
            foliageExcessSnrMax = -2.5f,
            foliageSnrVarMin = 7.0f,
            foliageMicroDopplerMin = 0.25f,
            sidelobeDr = mp.optDouble("sidelobe_dr_m", 0.80).toFloat(),
            sidelobeDvr = mp.optDouble("sidelobe_dvr_mps", 0.40).toFloat(),
            sidelobeMinDaz = mp.optDouble("sidelobe_min_daz_deg", 8.0).toFloat(),
            sidelobeMinDsnr = mp.optDouble("sidelobe_min_dsnr_db", 10.5).toFloat(),
            doubleBounceDr = mp.optDouble("double_bounce_dr_m", 1.50).toFloat(),
            doubleBounceDvr = mp.optDouble("double_bounce_dvr_mps", 0.65).toFloat(),
            doubleBounceMaxDaz = mp.optDouble("double_bounce_max_daz_deg", 6.0).toFloat(),
            doubleBounceMinDsnr = mp.optDouble("double_bounce_min_dsnr_db", 5.0).toFloat(),
            wakeBehindMin = mp.optDouble("wake_behind_min_m", 1.0).toFloat(),
            wakeBehindMax = mp.optDouble("wake_behind_max_m", 6.5).toFloat(),
            wakeMaxDaz = mp.optDouble("wake_max_daz_deg", 3.5).toFloat(),
            wakeMinDsnr = mp.optDouble("wake_min_dsnr_db", 8.0).toFloat(),
            mountX = 0.0f,
            mountY = 1.5f,
            zSign = zSign,
            azGrid = azGrid,
            gainLut = gainLut
        )
    }

    private fun packProfile(
        sigmaR: Float,
        sigmaThetaDeg: Float,
        sigmaVr: Float,
        staticDopplerFloor: Float,
        movingWorldVrGate: Float,
        sigmaZ0: Float,
        sigmaZPerM: Float,
        zReliableMaxRange: Float,
        overheadZMin: Float,
        groundZMax: Float,
        cfarSnrRef: Float,
        cfarSnrSlope: Float,
        foliageExcessSnrMax: Float,
        foliageSnrVarMin: Float,
        foliageMicroDopplerMin: Float,
        sidelobeDr: Float,
        sidelobeDvr: Float,
        sidelobeMinDaz: Float,
        sidelobeMinDsnr: Float,
        doubleBounceDr: Float,
        doubleBounceDvr: Float,
        doubleBounceMaxDaz: Float,
        doubleBounceMinDsnr: Float,
        wakeBehindMin: Float,
        wakeBehindMax: Float,
        wakeMaxDaz: Float,
        wakeMinDsnr: Float,
        mountX: Float,
        mountY: Float,
        zSign: Float,
        azGrid: FloatArray,
        gainLut: FloatArray
    ): FloatArray {
        val lutLen = min(azGrid.size, min(gainLut.size, MAX_LUT_LEN))
        val out = FloatArray(31 + 2 * lutLen)
        out[0] = sigmaR
        out[1] = sigmaThetaDeg
        out[2] = sigmaVr
        out[3] = staticDopplerFloor
        out[4] = movingWorldVrGate
        out[5] = sigmaZ0
        out[6] = sigmaZPerM
        out[7] = zReliableMaxRange
        out[8] = overheadZMin
        out[9] = groundZMax
        out[10] = cfarSnrRef
        out[11] = cfarSnrSlope
        out[12] = foliageExcessSnrMax
        out[13] = foliageSnrVarMin
        out[14] = foliageMicroDopplerMin
        out[15] = sidelobeDr
        out[16] = sidelobeDvr
        out[17] = sidelobeMinDaz
        out[18] = sidelobeMinDsnr
        out[19] = doubleBounceDr
        out[20] = doubleBounceDvr
        out[21] = doubleBounceMaxDaz
        out[22] = doubleBounceMinDsnr
        out[23] = wakeBehindMin
        out[24] = wakeBehindMax
        out[25] = wakeMaxDaz
        out[26] = wakeMinDsnr
        out[27] = mountX
        out[28] = mountY
        out[29] = zSign
        out[30] = lutLen.toFloat()
        for (i in 0 until lutLen) {
            out[31 + i] = azGrid[i]
            out[31 + lutLen + i] = gainLut[i]
        }
        return out
    }
}
