package com.bajajauto.roadsense.recording

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class RecordingHealthWatchdogTest {

    private fun baseInput(
        sec: Long,
        cameraFps: Float = 30f,
        radarExpected: Boolean = true,
        radarConnectedNow: Boolean = true,
        radarHz: Float = 20f,
        imuHz: Float = 200f,
        gnssHadLock: Boolean = true,
        gnssHz: Float = 1f
    ) = RecordingHealthWatchdog.HeartbeatInput(
        elapsedRecordingSec = sec,
        cameraExpected = true,
        cameraFps = cameraFps,
        radarExpected = radarExpected,
        radarConnectedNow = radarConnectedNow,
        radarHz = radarHz,
        imuExpected = true,
        imuHz = imuHz,
        gnssHadSatLock = gnssHadLock,
        gnssHz = gnssHz
    )

    @Test
    fun suppressesAlertsDuringStartupGraceAndAlertsAfter3sCriticalStall() {
        val wd = RecordingHealthWatchdog()

        // First 4 seconds are inside 5s startup grace: 0 fps camera does NOT alert
        for (sec in 0L..4L) {
            assertTrue(wd.evaluateTick(baseInput(sec = sec, cameraFps = 0f)).isEmpty())
        }

        // Seconds 5, 6 = 2s stall (below 3s threshold)
        assertTrue(wd.evaluateTick(baseInput(sec = 5L, cameraFps = 0f)).isEmpty())
        assertTrue(wd.evaluateTick(baseInput(sec = 6L, cameraFps = 0f)).isEmpty())

        // Second 7 = 3rd stalled second -> CRITICAL alert + chime
        val events = wd.evaluateTick(baseInput(sec = 7L, cameraFps = 0f))
        assertEquals(1, events.size)
        assertEquals("CAMERA", events[0].sensor)
        assertFalse(events[0].isRecovered)
        assertEquals(RecordingHealthWatchdog.Severity.CRITICAL, events[0].severity)
        assertTrue(events[0].shouldPlayChime)
        assertTrue(wd.hasActiveCriticalStall())

        // Continued stall does not repeat alert; recovery clears and emits recovery event
        assertTrue(wd.evaluateTick(baseInput(sec = 8L, cameraFps = 0f)).isEmpty())
        val recovered = wd.evaluateTick(baseInput(sec = 9L, cameraFps = 30f))
        assertEquals(1, recovered.size)
        assertEquals("CAMERA", recovered[0].sensor)
        assertTrue(recovered[0].isRecovered)
        assertFalse(wd.hasActiveCriticalStall())
    }

    @Test
    fun enforcesChimeCooldownAcrossSensorsAndEmitsGnssWarningAt15s() {
        val wd = RecordingHealthWatchdog()

        // Trigger radar disconnect stall at sec 5..7 -> plays chime at sec 7
        wd.evaluateTick(baseInput(sec = 5L, radarConnectedNow = false, radarHz = 0f))
        wd.evaluateTick(baseInput(sec = 6L, radarConnectedNow = false, radarHz = 0f))
        val radarEvt = wd.evaluateTick(baseInput(sec = 7L, radarConnectedNow = false, radarHz = 0f))
        assertEquals(1, radarEvt.size)
        assertEquals("RADAR", radarEvt[0].sensor)
        assertTrue(radarEvt[0].shouldPlayChime)

        // IMU stalls immediately after at sec 8..10 -> alert fires, but chime suppressed by 30s cooldown
        wd.evaluateTick(baseInput(sec = 8L, radarConnectedNow = false, radarHz = 0f, imuHz = 0f))
        wd.evaluateTick(baseInput(sec = 9L, radarConnectedNow = false, radarHz = 0f, imuHz = 0f))
        val imuEvt = wd.evaluateTick(baseInput(sec = 10L, radarConnectedNow = false, radarHz = 0f, imuHz = 0f))
        assertEquals(1, imuEvt.size)
        assertEquals("IMU", imuEvt[0].sensor)
        assertFalse(imuEvt[0].shouldPlayChime)

        // Recover IMU & Radar, check GNSS 15s WARN
        wd.evaluateTick(baseInput(sec = 11L))
        var gnssWarned = false
        for (s in 12L..26L) {
            val evts = wd.evaluateTick(baseInput(sec = s, gnssHz = 0f))
            if (evts.any { it.sensor == "GNSS" && !it.isRecovered && it.severity == RecordingHealthWatchdog.Severity.WARN }) {
                gnssWarned = true
            }
        }
        assertTrue("Expected GNSS WARN after 15s with 0 fixes", gnssWarned)
    }
}
