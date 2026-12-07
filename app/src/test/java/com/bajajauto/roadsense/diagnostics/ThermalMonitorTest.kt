package com.bajajauto.roadsense.diagnostics

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ThermalMonitorTest {

    @Test
    fun classifyCombinesPowerManagerStatusAndBatteryTempFallback() {
        assertEquals(ThermalSeverity.NOMINAL, ThermalMonitor.classify(0, 34.0f))
        assertEquals(ThermalSeverity.LIGHT, ThermalMonitor.classify(1, 36.0f))
        assertEquals(ThermalSeverity.MODERATE, ThermalMonitor.classify(2, 35.0f))
        assertEquals(ThermalSeverity.SEVERE, ThermalMonitor.classify(3, 35.0f))
        assertEquals(ThermalSeverity.CRITICAL, ThermalMonitor.classify(4, 35.0f))

        // API 28 or NONE OEM fallback using battery temperature thresholds
        assertEquals(ThermalSeverity.NOMINAL, ThermalMonitor.classify(null, 39.9f))
        assertEquals(ThermalSeverity.MODERATE, ThermalMonitor.classify(null, 40.0f))
        assertEquals(ThermalSeverity.SEVERE, ThermalMonitor.classify(0, 45.0f))
        assertEquals(ThermalSeverity.CRITICAL, ThermalMonitor.classify(4, 41.0f))
    }

    @Test
    fun thermalAndBatteryAutoStopThresholdsBehaveSafely() {
        // Thermal auto-stop triggers immediately at CRITICAL OS status, or after 2 ticks >= 48C
        assertTrue(ThermalMonitor.shouldAutoStopForThermal(ThermalSeverity.CRITICAL, 42.0f, 0))
        assertFalse(ThermalMonitor.shouldAutoStopForThermal(ThermalSeverity.SEVERE, 48.5f, 1))
        assertTrue(ThermalMonitor.shouldAutoStopForThermal(ThermalSeverity.SEVERE, 48.0f, 2))
        assertFalse(ThermalMonitor.shouldAutoStopForThermal(ThermalSeverity.SEVERE, 46.0f, 5))

        // Battery <= 0 (uninitialized reading) never auto-stops
        assertFalse(ThermalMonitor.shouldAutoStopForBattery(0, isCharging = false))
        assertFalse(ThermalMonitor.shouldAutoStopForBattery(-1, isCharging = false))

        // Discharging <= 6% auto-stops; 7% does not
        assertTrue(ThermalMonitor.shouldAutoStopForBattery(6, isCharging = false))
        assertFalse(ThermalMonitor.shouldAutoStopForBattery(7, isCharging = false))

        // Charging suppresses 6% stop, except hard floor <= 4%
        assertFalse(ThermalMonitor.shouldAutoStopForBattery(6, isCharging = true))
        assertTrue(ThermalMonitor.shouldAutoStopForBattery(4, isCharging = true))
    }
}
