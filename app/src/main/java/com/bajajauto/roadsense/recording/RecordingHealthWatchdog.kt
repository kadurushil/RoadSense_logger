package com.bajajauto.roadsense.recording

/**
 * Pure 1 Hz sensor-heartbeat watchdog during active recording sessions.
 *
 * Tracks consecutive zero-rate seconds for Camera, Radar (when attached), IMU, and GNSS
 * after a 5-second startup warmup window so cold HAL settles don't trigger false alarms.
 */
class RecordingHealthWatchdog {

    companion object {
        const val STARTUP_GRACE_SEC = 5L
        const val CRITICAL_STALL_THRESHOLD_SEC = 3
        const val GNSS_STALL_THRESHOLD_SEC = 15
        const val CHIME_COOLDOWN_SEC = 30L
    }

    enum class Severity {
        WARN,
        CRITICAL
    }

    data class HeartbeatInput(
        val elapsedRecordingSec: Long,
        val cameraExpected: Boolean,
        val cameraFps: Float,
        val radarExpected: Boolean,
        val radarConnectedNow: Boolean,
        val radarHz: Float,
        val imuExpected: Boolean,
        val imuHz: Float,
        val gnssHadSatLock: Boolean,
        val gnssHz: Float
    )

    data class WatchdogEvent(
        val sensor: String,
        val isRecovered: Boolean,
        val severity: Severity,
        val message: String,
        val shouldPlayChime: Boolean
    )

    private var cameraStallSec = 0
    private var radarStallSec = 0
    private var imuStallSec = 0
    private var gnssStallSec = 0

    private var cameraAlerted = false
    private var radarAlerted = false
    private var imuAlerted = false
    private var gnssAlerted = false

    private var lastChimeElapsedSec = -CHIME_COOLDOWN_SEC

    fun reset() {
        cameraStallSec = 0
        radarStallSec = 0
        imuStallSec = 0
        gnssStallSec = 0
        cameraAlerted = false
        radarAlerted = false
        imuAlerted = false
        gnssAlerted = false
        lastChimeElapsedSec = -CHIME_COOLDOWN_SEC
    }

    fun hasActiveCriticalStall(): Boolean = cameraAlerted || radarAlerted || imuAlerted

    fun evaluateTick(input: HeartbeatInput): List<WatchdogEvent> {
        if (input.elapsedRecordingSec < STARTUP_GRACE_SEC) {
            return emptyList()
        }

        val events = ArrayList<WatchdogEvent>(2)
        val canChimeNow = (input.elapsedRecordingSec - lastChimeElapsedSec) >= CHIME_COOLDOWN_SEC
        var chimedThisTick = false

        fun consumeChime(): Boolean {
            if (!chimedThisTick && canChimeNow) {
                chimedThisTick = true
                lastChimeElapsedSec = input.elapsedRecordingSec
                return true
            }
            return false
        }

        // 1. Camera FPS watchdog
        if (input.cameraExpected) {
            if (input.cameraFps <= 0f) {
                cameraStallSec++
                if (!cameraAlerted && cameraStallSec >= CRITICAL_STALL_THRESHOLD_SEC) {
                    cameraAlerted = true
                    events.add(
                        WatchdogEvent(
                            sensor = "CAMERA",
                            isRecovered = false,
                            severity = Severity.CRITICAL,
                            message = "CAMERA STALLED (0 fps for ${cameraStallSec}s)",
                            shouldPlayChime = consumeChime()
                        )
                    )
                }
            } else {
                if (cameraAlerted) {
                    events.add(
                        WatchdogEvent(
                            sensor = "CAMERA",
                            isRecovered = true,
                            severity = Severity.CRITICAL,
                            message = "Camera stream recovered",
                            shouldPlayChime = false
                        )
                    )
                }
                cameraStallSec = 0
                cameraAlerted = false
            }
        }

        // 2. Radar USB / stream watchdog (only if radar was active/connected in this session)
        if (input.radarExpected) {
            if (!input.radarConnectedNow || input.radarHz <= 0f) {
                radarStallSec++
                if (!radarAlerted && radarStallSec >= CRITICAL_STALL_THRESHOLD_SEC) {
                    radarAlerted = true
                    val reason = if (!input.radarConnectedNow) "RADAR USB DISCONNECTED" else "RADAR STREAM LOST (0 Hz)"
                    events.add(
                        WatchdogEvent(
                            sensor = "RADAR",
                            isRecovered = false,
                            severity = Severity.CRITICAL,
                            message = "$reason for ${radarStallSec}s",
                            shouldPlayChime = consumeChime()
                        )
                    )
                }
            } else {
                if (radarAlerted) {
                    events.add(
                        WatchdogEvent(
                            sensor = "RADAR",
                            isRecovered = true,
                            severity = Severity.CRITICAL,
                            message = "Radar stream recovered",
                            shouldPlayChime = false
                        )
                    )
                }
                radarStallSec = 0
                radarAlerted = false
            }
        }

        // 3. IMU watchdog
        if (input.imuExpected) {
            if (input.imuHz <= 0f) {
                imuStallSec++
                if (!imuAlerted && imuStallSec >= CRITICAL_STALL_THRESHOLD_SEC) {
                    imuAlerted = true
                    events.add(
                        WatchdogEvent(
                            sensor = "IMU",
                            isRecovered = false,
                            severity = Severity.CRITICAL,
                            message = "IMU STALLED (0 Hz for ${imuStallSec}s)",
                            shouldPlayChime = consumeChime()
                        )
                    )
                }
            } else {
                if (imuAlerted) {
                    events.add(
                        WatchdogEvent(
                            sensor = "IMU",
                            isRecovered = true,
                            severity = Severity.CRITICAL,
                            message = "IMU stream recovered",
                            shouldPlayChime = false
                        )
                    )
                }
                imuStallSec = 0
                imuAlerted = false
            }
        }

        // 4. GNSS dropout watchdog (non-fatal warning after 15s once lock was previously active)
        if (input.gnssHadSatLock) {
            if (input.gnssHz <= 0f) {
                gnssStallSec++
                if (!gnssAlerted && gnssStallSec >= GNSS_STALL_THRESHOLD_SEC) {
                    gnssAlerted = true
                    events.add(
                        WatchdogEvent(
                            sensor = "GNSS",
                            isRecovered = false,
                            severity = Severity.WARN,
                            message = "GNSS SIGNAL LOST (>15s no fixes)",
                            shouldPlayChime = false
                        )
                    )
                }
            } else {
                if (gnssAlerted) {
                    events.add(
                        WatchdogEvent(
                            sensor = "GNSS",
                            isRecovered = true,
                            severity = Severity.WARN,
                            message = "GNSS signal recovered",
                            shouldPlayChime = false
                        )
                    )
                }
                gnssStallSec = 0
                gnssAlerted = false
            }
        }

        return events
    }
}
