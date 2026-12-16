package com.bajajauto.roadsense.perception

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class RadarPerceptionProfileAndModeTest {

    @Test
    fun trackerSourceModeCyclesCleanly() {
        assertEquals(TrackerSourceMode.CUSTOM, TrackerSourceMode.ONBOARD.next())
        assertEquals(TrackerSourceMode.DUAL, TrackerSourceMode.CUSTOM.next())
        assertEquals(TrackerSourceMode.ONBOARD, TrackerSourceMode.DUAL.next())
        assertFalse(TrackerSourceMode.ONBOARD.needsCustomEngine)
        assertTrue(TrackerSourceMode.CUSTOM.needsCustomEngine)
        assertTrue(TrackerSourceMode.DUAL.needsCustomEngine)
    }

    @Test
    fun bundledSensorProfileJsonParsesWithExactSafetyClamps() {
        val assetFile = File("src/main/assets/radar_sensor_profile.json")
        assertTrue("Expected bundled asset at ${assetFile.absolutePath}", assetFile.isFile)
        val packed = RadarSensorProfileLoader.parseProfileJson(assetFile.readText())
        assertTrue("Packed profile must contain header + LUT", packed.size >= 31 + 50)
        // Floors & safety clamps matching tools/radar_perception_core/profile.py
        assertTrue("sigma_r_m floored >= 0.20", packed[0] >= 0.20f)
        assertTrue("sigma_theta floored >= 0.90", packed[1] >= 0.90f)
        assertTrue("overhead_z_min_m clamped >= 3.85", packed[8] >= 3.85f)
        assertEquals(-1.0f, packed[29], 1e-4f) // z_sign = -1.0 for legacy inverted DSP
        val lutLen = packed[30].toInt()
        assertEquals(25, lutLen)
        for (i in 0 until lutLen) {
            assertTrue("Gain LUT must be <= 0.0 dB at idx $i", packed[31 + lutLen + i] <= 0.0f)
        }
    }

    @Test
    fun nativeWrapperFailsGracefullyOnHostJvmWithoutAndroidSo() {
        // On desktop JVM unit tests, Android libradar_perception.so is not loaded; must not crash.
        assertFalse(RadarPerceptionNative.isNativeAvailable)
        RadarPerceptionNative().use { native ->
            assertFalse(native.isReady)
            assertEquals(0, native.apiVersion())
        }
    }
}
