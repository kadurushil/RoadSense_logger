package com.bajajauto.roadsense.vision

import com.bajajauto.roadsense.diagnostics.ThermalSeverity

/**
 * Thermal self-preservation policy for on-device Vision inference (Spec 122 §1):
 * - NOMINAL (< 40°C): 10 Hz target cadence (100 ms interval)
 * - LIGHT: throttle to 5 Hz (200 ms interval)
 * - MODERATE or >= 43.0°C: auto-pause inference so the 48°C recording cutoff is never reached early
 */
object VisionThermalGuard {
    const val PAUSE_BATTERY_TEMP_C = 43.0f

    fun evaluate(severity: ThermalSeverity, batteryTempC: Float): VisionThermalMode {
        if (severity.rank >= ThermalSeverity.MODERATE.rank ||
            (batteryTempC > 0f && batteryTempC >= PAUSE_BATTERY_TEMP_C)
        ) {
            return VisionThermalMode.PAUSED_HOT
        }
        if (severity == ThermalSeverity.LIGHT) {
            return VisionThermalMode.THROTTLED_5HZ
        }
        return VisionThermalMode.NOMINAL_10HZ
    }
}
