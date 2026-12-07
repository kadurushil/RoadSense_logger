package com.bajajauto.roadsense.diagnostics

import android.content.Context
import android.os.Build
import android.os.PowerManager

/**
 * Thermal severity tiers derived from Android PowerManager Thermal API (API 29+)
 * with battery-temperature fallback for older HALs.
 * Policy: warns at MODERATE/SEVERE and authorizes graceful auto-stop at CRITICAL or sustained >= 48°C.
 */
enum class ThermalSeverity(val hudTag: String, val rank: Int) {
    NOMINAL("", 0),
    LIGHT("", 1),
    MODERATE("THRM", 2),
    SEVERE("HOT!", 3),
    CRITICAL("CRIT!", 4)
}

class ThermalMonitor(
    context: Context,
    private val onSeverityChanged: ((ThermalSeverity, Int?) -> Unit)? = null
) {
    private val appContext = context.applicationContext
    private val powerManager = appContext.getSystemService(Context.POWER_SERVICE) as? PowerManager

    @Volatile
    var latestPmThermalStatus: Int? = null
        private set

    private var listener: Any? = null

    init {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q && powerManager != null) {
            try {
                latestPmThermalStatus = powerManager.currentThermalStatus
                val cb = PowerManager.OnThermalStatusChangedListener { status ->
                    latestPmThermalStatus = status
                    val sev = classify(status, -1f)
                    onSeverityChanged?.invoke(sev, status)
                }
                powerManager.addThermalStatusListener(appContext.mainExecutor, cb)
                listener = cb
            } catch (_: Exception) {
            }
        }
    }

    fun currentSeverity(batteryTempC: Float): ThermalSeverity {
        val status = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q && powerManager != null) {
            try {
                powerManager.currentThermalStatus.also { latestPmThermalStatus = it }
            } catch (_: Exception) {
                latestPmThermalStatus
            }
        } else {
            latestPmThermalStatus
        }
        return classify(status, batteryTempC)
    }

    fun release() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q && powerManager != null) {
            val cb = listener as? PowerManager.OnThermalStatusChangedListener
            if (cb != null) {
                try {
                    powerManager.removeThermalStatusListener(cb)
                } catch (_: Exception) {
                }
            }
        }
        listener = null
    }

    companion object {
        const val BATTERY_WARN_TEMP_C = 40.0f
        const val BATTERY_SEVERE_TEMP_C = 45.0f
        const val BATTERY_CRITICAL_TEMP_C = 48.0f
        const val SUSTAINED_CRITICAL_TEMP_TICKS = 2 // 2 x 10s polls = 20s sustained >= 48°C

        const val BATTERY_WARN_LOW_PCT = 15
        const val BATTERY_CRITICAL_STOP_PCT = 6
        const val BATTERY_HARD_FLOOR_PCT = 4

        fun classify(pmThermalStatus: Int?, batteryTempC: Float): ThermalSeverity {
            val pmSeverity = when (pmThermalStatus) {
                null, 0 -> ThermalSeverity.NOMINAL // THERMAL_STATUS_NONE
                1 -> ThermalSeverity.LIGHT         // THERMAL_STATUS_LIGHT
                2 -> ThermalSeverity.MODERATE      // THERMAL_STATUS_MODERATE
                3 -> ThermalSeverity.SEVERE        // THERMAL_STATUS_SEVERE
                in 4..10 -> ThermalSeverity.CRITICAL // CRITICAL / EMERGENCY / SHUTDOWN
                else -> ThermalSeverity.NOMINAL
            }
            val batSeverity = when {
                batteryTempC >= BATTERY_SEVERE_TEMP_C -> ThermalSeverity.SEVERE
                batteryTempC >= BATTERY_WARN_TEMP_C -> ThermalSeverity.MODERATE
                else -> ThermalSeverity.NOMINAL
            }
            return if (pmSeverity.rank >= batSeverity.rank) pmSeverity else batSeverity
        }

        /**
         * Returns true when active recording should gracefully stop and save MP4 before OS thermal eviction.
         */
        fun shouldAutoStopForThermal(
            severity: ThermalSeverity,
            batteryTempC: Float,
            sustainedCriticalTempTicks: Int
        ): Boolean {
            return severity == ThermalSeverity.CRITICAL ||
                (batteryTempC >= BATTERY_CRITICAL_TEMP_C && sustainedCriticalTempTicks >= SUSTAINED_CRITICAL_TEMP_TICKS)
        }

        /**
         * Returns true when battery level is low enough that Samsung HAL / OS power loss risks corrupting MP4.
         * Expects a valid [batteryPct] > 0 (ignores 0 before first sticky broadcast read).
         */
        fun shouldAutoStopForBattery(
            batteryPct: Int,
            isCharging: Boolean
        ): Boolean {
            if (batteryPct <= 0) return false
            if (batteryPct <= BATTERY_HARD_FLOOR_PCT) return true
            return !isCharging && batteryPct <= BATTERY_CRITICAL_STOP_PCT
        }
    }
}
