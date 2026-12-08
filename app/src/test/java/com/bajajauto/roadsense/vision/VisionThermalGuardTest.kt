package com.bajajauto.roadsense.vision

import com.bajajauto.roadsense.diagnostics.ThermalSeverity
import org.junit.Assert.assertEquals
import org.junit.Test

class VisionThermalGuardTest {

    @Test
    fun `nominal severity under 43C runs at 10 Hz`() {
        assertEquals(VisionThermalMode.NOMINAL_10HZ, VisionThermalGuard.evaluate(ThermalSeverity.NOMINAL, 36.5f))
    }

    @Test
    fun `light severity throttles to 5 Hz`() {
        assertEquals(VisionThermalMode.THROTTLED_5HZ, VisionThermalGuard.evaluate(ThermalSeverity.LIGHT, 39.0f))
    }

    @Test
    fun `moderate severity or 43C pauses inference`() {
        assertEquals(VisionThermalMode.PAUSED_HOT, VisionThermalGuard.evaluate(ThermalSeverity.MODERATE, 38.0f))
        assertEquals(VisionThermalMode.PAUSED_HOT, VisionThermalGuard.evaluate(ThermalSeverity.NOMINAL, 43.0f))
        assertEquals(VisionThermalMode.PAUSED_HOT, VisionThermalGuard.evaluate(ThermalSeverity.SEVERE, 45.5f))
    }
}
