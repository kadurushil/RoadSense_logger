package com.bajajauto.roadsense.ui

import androidx.compose.runtime.Immutable
import com.bajajauto.roadsense.acquisition.RadarConnectionState
import com.bajajauto.roadsense.camera.CameraEngineState
import com.bajajauto.roadsense.canedge.ingestion.CanedgeSyncPlanner
import com.bajajauto.roadsense.canedge.model.CanedgeHudPhase
import com.bajajauto.roadsense.canedge.model.CanedgeSyncStats
import com.bajajauto.roadsense.diagnostics.ThermalMonitor
import com.bajajauto.roadsense.diagnostics.ThermalSeverity
import com.bajajauto.roadsense.gnss.GnssLocationManager
import com.bajajauto.roadsense.gnss.GnssState
import com.bajajauto.roadsense.recording.StorageHealth
import java.util.Locale

/**
 * Traffic-light severity used across the top HUD and sensor readiness badges.
 */
enum class SensorHudTone {
    GREEN,
    YELLOW,
    CYAN,
    RED
}

/**
 * Rendered pill text variants for a single sensor.
 * [fullValue] is attempted first; [compactValue] is used automatically when horizontal space is tight.
 */
@Immutable
data class SensorPillStatus(
    val fullValue: String,
    val compactValue: String,
    val tone: SensorHudTone
)

@Immutable
data class PreflightReadiness(
    val label: String,
    val tone: SensorHudTone,
    val isHardBlocked: Boolean,
    val shouldAutoPrompt: Boolean,
    val blockReason: String? = null
)

/**
 * Pure traffic-light readiness evaluator for all 5 vehicle sensors (RADAR, CAM, GPS, IMU, CAN)
 * plus overall pre-flight Power & Recording gating.
 */
object SensorReadinessEvaluator {

    fun evaluateRadar(
        connState: RadarConnectionState,
        radarHz: Float,
        isRecording: Boolean,
        radarDroppedMidRecording: Boolean
    ): SensorPillStatus {
        return when (connState) {
            is RadarConnectionState.Error -> SensorPillStatus("ERR", "ERR", SensorHudTone.RED)
            is RadarConnectionState.Disconnected -> {
                if (isRecording && radarDroppedMidRecording) {
                    SensorPillStatus("ERR", "ERR", SensorHudTone.RED)
                } else {
                    SensorPillStatus("OFF", "OFF", SensorHudTone.RED)
                }
            }
            is RadarConnectionState.Connecting -> SensorPillStatus("WAIT", "WAIT", SensorHudTone.YELLOW)
            is RadarConnectionState.Reconnecting -> SensorPillStatus("RECONN", "REC", SensorHudTone.YELLOW)
            is RadarConnectionState.Connected -> {
                when {
                    radarDroppedMidRecording && radarHz <= 0f -> SensorPillStatus("ERR", "ERR", SensorHudTone.RED)
                    radarHz >= 15f -> {
                        val hz = String.format(Locale.US, "%.1fHz", radarHz)
                        SensorPillStatus("$hz OK", hz, SensorHudTone.GREEN)
                    }
                    radarHz > 0f -> {
                        val hz = String.format(Locale.US, "%.1fHz", radarHz)
                        SensorPillStatus(hz, hz, SensorHudTone.YELLOW)
                    }
                    else -> SensorPillStatus("WAIT", "WAIT", SensorHudTone.YELLOW)
                }
            }
        }
    }

    fun evaluateCamera(
        engineState: CameraEngineState,
        cameraFps: Float
    ): SensorPillStatus {
        if (engineState is CameraEngineState.Error) {
            return SensorPillStatus("ERR", "ERR", SensorHudTone.RED)
        }
        if (cameraFps >= 20f) {
            val fps = String.format(Locale.US, "%.0ffps", cameraFps)
            return SensorPillStatus("$fps OK", fps, SensorHudTone.GREEN)
        }
        if (cameraFps > 0f) {
            val fps = String.format(Locale.US, "%.0ffps", cameraFps)
            return SensorPillStatus(fps, fps, SensorHudTone.YELLOW)
        }
        return when (engineState) {
            is CameraEngineState.Opening,
            is CameraEngineState.Previewing,
            is CameraEngineState.Recording -> SensorPillStatus("WAIT", "WAIT", SensorHudTone.YELLOW)
            is CameraEngineState.Standby -> SensorPillStatus("STBY", "STBY", SensorHudTone.YELLOW)
            is CameraEngineState.Closed -> SensorPillStatus("OFF", "OFF", SensorHudTone.RED)
            is CameraEngineState.Error -> SensorPillStatus("ERR", "ERR", SensorHudTone.RED)
        }
    }

    fun evaluateGnss(
        gnssState: GnssState,
        gnssHz: Float
    ): SensorPillStatus {
        return when (gnssState) {
            is GnssState.Error -> SensorPillStatus("ERR", "ERR", SensorHudTone.RED)
            is GnssState.Disabled -> SensorPillStatus("OFF", "OFF", SensorHudTone.RED)
            is GnssState.Searching -> SensorPillStatus("SRCH", "SRCH", SensorHudTone.YELLOW)
            is GnssState.Active -> {
                val fix = gnssState.fix
                when {
                    GnssLocationManager.hasTrueSatelliteLock(fix.provider, fix.satellitesUsed, gnssHz) -> {
                        val hz = String.format(Locale.US, "%.1fHz", gnssHz)
                        SensorPillStatus("$hz OK", hz, SensorHudTone.GREEN)
                    }
                    fix.provider.equals("network", ignoreCase = true) ||
                        fix.provider.equals("fused", ignoreCase = true) -> {
                        SensorPillStatus("NET", "NET", SensorHudTone.YELLOW)
                    }
                    gnssHz > 0f -> {
                        val hz = String.format(Locale.US, "%.1fHz", gnssHz)
                        SensorPillStatus(hz, hz, SensorHudTone.YELLOW)
                    }
                    else -> SensorPillStatus("SRCH", "SRCH", SensorHudTone.YELLOW)
                }
            }
        }
    }

    fun evaluateImu(
        imuHz: Float,
        isMonitoring: Boolean,
        isRecording: Boolean
    ): SensorPillStatus {
        return when {
            imuHz >= 80f -> {
                val hz = String.format(Locale.US, "%.0fHz", imuHz)
                SensorPillStatus("$hz OK", hz, SensorHudTone.GREEN)
            }
            imuHz > 0f -> {
                val hz = String.format(Locale.US, "%.0fHz", imuHz)
                SensorPillStatus(hz, hz, SensorHudTone.YELLOW)
            }
            isRecording -> SensorPillStatus("ERR", "ERR", SensorHudTone.RED)
            isMonitoring -> SensorPillStatus("WAIT", "WAIT", SensorHudTone.YELLOW)
            else -> SensorPillStatus("OFF", "OFF", SensorHudTone.RED)
        }
    }

    fun evaluateCan(stats: CanedgeSyncStats): SensorPillStatus {
        return when (stats.hudPhase) {
            CanedgeHudPhase.OFFLINE -> SensorPillStatus("OFF", "OFF", SensorHudTone.RED)
            CanedgeHudPhase.ERROR -> SensorPillStatus("ERR", "ERR", SensorHudTone.RED)
            CanedgeHudPhase.OFFLINE_PENDING -> {
                val lbl = "${stats.pendingSessionsCount}P"
                SensorPillStatus(lbl, lbl, SensorHudTone.YELLOW)
            }
            CanedgeHudPhase.SCANNING -> SensorPillStatus("SCAN", "SCAN", SensorHudTone.YELLOW)
            CanedgeHudPhase.CALIBRATING -> SensorPillStatus("CAL", "CAL", SensorHudTone.YELLOW)
            CanedgeHudPhase.PAUSED_RECORDING -> SensorPillStatus("PAUSE", "PAUSE", SensorHudTone.YELLOW)
            CanedgeHudPhase.WAITING_FINAL_CHUNK -> SensorPillStatus("WAIT", "WAIT", SensorHudTone.YELLOW)
            CanedgeHudPhase.SYNCING -> {
                val pct = (stats.overallProgress * 100f).toInt().coerceIn(0, 99)
                val totalFiles = if (stats.targetScopeFiles > 0) stats.targetScopeFiles else stats.queueTotalFiles
                val doneFiles = if (stats.targetScopeFiles > 0) {
                    stats.poolSyncedFiles.coerceIn(0, totalFiles)
                } else {
                    stats.queueCompletedFiles.coerceIn(0, totalFiles)
                }
                val etaTag = CanedgeSyncPlanner.formatCompactEta(stats.etaSeconds)
                val full = when {
                    totalFiles > 1 && etaTag.isNotEmpty() -> "$pct% $doneFiles/$totalFiles ~$etaTag"
                    totalFiles > 1 -> "$pct% $doneFiles/$totalFiles"
                    etaTag.isNotEmpty() -> "$pct% ~$etaTag"
                    else -> "$pct%"
                }
                val compact = when {
                    totalFiles > 1 && etaTag.isNotEmpty() -> "$doneFiles/$totalFiles ~$etaTag"
                    etaTag.isNotEmpty() -> "$pct% ~$etaTag"
                    else -> "$pct%"
                }
                SensorPillStatus(full, compact, SensorHudTone.CYAN)
            }
            CanedgeHudPhase.CONNECTED_SYNCED -> SensorPillStatus("OK", "OK", SensorHudTone.GREEN)
        }
    }

    fun evaluatePower(
        batteryPct: Int,
        isCharging: Boolean,
        thermalSeverity: ThermalSeverity,
        hasValidBatteryReading: Boolean = batteryPct > 0
    ): SensorHudTone {
        if (hasValidBatteryReading && ThermalMonitor.shouldAutoStopForBattery(batteryPct, isCharging)) {
            return SensorHudTone.RED
        }
        if (thermalSeverity.rank >= ThermalSeverity.SEVERE.rank) {
            return SensorHudTone.RED
        }
        if ((hasValidBatteryReading && batteryPct <= ThermalMonitor.BATTERY_CRITICAL_STOP_PCT) ||
            (hasValidBatteryReading && !isCharging && batteryPct <= ThermalMonitor.BATTERY_WARN_LOW_PCT) ||
            thermalSeverity == ThermalSeverity.MODERATE
        ) {
            return SensorHudTone.YELLOW
        }
        return SensorHudTone.GREEN
    }

    fun evaluatePreflightOverall(
        radarTone: SensorHudTone,
        gpsTone: SensorHudTone,
        cameraState: CameraEngineState,
        imuTone: SensorHudTone,
        storageHealth: StorageHealth,
        batteryPct: Int,
        isCharging: Boolean,
        thermalSeverity: ThermalSeverity,
        hasValidBatteryReading: Boolean = batteryPct > 0
    ): PreflightReadiness {
        val powerTone = evaluatePower(batteryPct, isCharging, thermalSeverity, hasValidBatteryReading)
        val batteryBlocked = hasValidBatteryReading && ThermalMonitor.shouldAutoStopForBattery(batteryPct, isCharging)
        val thermalBlocked = thermalSeverity == ThermalSeverity.CRITICAL
        val storageBlocked = storageHealth == StorageHealth.CRITICAL_STOP

        val isHardBlocked = storageBlocked || batteryBlocked || thermalBlocked
        val blockReason = when {
            storageBlocked -> "Storage critical (< 500 MB free) — free space before recording"
            batteryBlocked -> "Battery critical ($batteryPct% <= ${ThermalMonitor.BATTERY_CRITICAL_STOP_PCT}%) — connect charger to avoid MP4 loss"
            thermalBlocked -> "Device thermal CRITICAL — let phone cool before recording"
            else -> null
        }

        val camError = cameraState is CameraEngineState.Error
        val imuError = imuTone == SensorHudTone.RED

        val (label, tone) = when {
            storageBlocked -> "STORAGE BLOCKED" to SensorHudTone.RED
            batteryBlocked -> "BATTERY LOW" to SensorHudTone.RED
            thermalBlocked -> "THERMAL CRIT" to SensorHudTone.RED
            radarTone == SensorHudTone.GREEN &&
                gpsTone == SensorHudTone.GREEN &&
                storageHealth == StorageHealth.OK &&
                !camError &&
                !imuError &&
                powerTone == SensorHudTone.GREEN -> "FLIGHT READY" to SensorHudTone.GREEN
            else -> "PARTIAL READY" to SensorHudTone.YELLOW
        }

        // Auto-prompt preflight even when "Prompt before REC" is unchecked if any critical subsystem needs attention
        val shouldAutoPrompt = isHardBlocked ||
            powerTone == SensorHudTone.RED ||
            (hasValidBatteryReading && !isCharging && batteryPct <= ThermalMonitor.BATTERY_WARN_LOW_PCT) ||
            storageHealth != StorageHealth.OK ||
            camError ||
            imuError ||
            radarTone == SensorHudTone.RED ||
            gpsTone == SensorHudTone.RED

        return PreflightReadiness(
            label = label,
            tone = tone,
            isHardBlocked = isHardBlocked,
            shouldAutoPrompt = shouldAutoPrompt,
            blockReason = blockReason
        )
    }
}
