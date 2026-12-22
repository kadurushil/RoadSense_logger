package com.bajajauto.roadsense.recording

import android.os.Build
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Structured run metadata stamped into `session_metadata.json` for automated PC A/B DSP grouping.
 */
data class SessionTags(
    val vehicleId: String = "",
    val dspFirmwareBuild: String = "",
    val mountType: String = "Hard Mount",
    val lightingCondition: String = "Daylight",
    val notes: String = ""
) {
    fun compactSummary(): String {
        val parts = mutableListOf<String>()
        if (vehicleId.isNotBlank()) parts.add(vehicleId.trim())
        if (dspFirmwareBuild.isNotBlank()) parts.add(dspFirmwareBuild.trim())
        if (mountType.isNotBlank()) parts.add(mountType.trim())
        if (lightingCondition.isNotBlank()) parts.add(lightingCondition.trim())
        return if (parts.isEmpty()) "Untagged" else parts.joinToString(" • ")
    }

    fun toJson(): JSONObject = JSONObject().apply {
        put("vehicleId", vehicleId)
        put("dspFirmwareBuild", dspFirmwareBuild)
        put("mountType", mountType)
        put("lightingCondition", lightingCondition)
        put("notes", notes)
    }
}

/**
 * Metadata descriptor for a multi-sensor recording session.
 * Tracks wall-clock and monotonic timestamps for synchronization across Radar, GNSS, and Camera.
 */
data class SessionInfo(
    val sessionId: String,
    val sessionDir: File,
    val radarDir: File,
    val gnssDir: File = File(sessionDir, "gnss"),
    val cameraDir: File = File(sessionDir, "camera"),
    val canDir: File = File(sessionDir, "can"),
    val imuDir: File = File(sessionDir, "imu"),
    val syncDir: File = File(sessionDir, "sync"),
    val startTimeWallMs: Long,
    val startTimeMonotonicNs: Long,
    var stopTimeWallMs: Long? = null,
    var stopTimeMonotonicNs: Long? = null,
    var totalRadarFrames: Long = 0L,
    var totalRadarBytes: Long = 0L,
    var totalGnssFixes: Long = 0L,
    var totalCameraFrames: Long = 0L,
    var totalImuFrames: Long = 0L,
    var crossSensorSyncJson: JSONObject? = null,
    var syncAuditResult: SessionSyncAuditor.AuditResult? = null,
    var canSyncStatus: String? = null,
    var canClockOffsetMs: Long? = null,
    var totalRadarSalvagedFrames: Long = 0L,
    var totalRadarSequenceDrops: Long = 0L,
    var totalImuDroppedFrames: Long = 0L,
    var totalRadarQueueDrops: Long = 0L,
    var mp4IntegrityValid: Boolean? = null,
    var peakThermalSeverity: String = "NOMINAL",
    var peakBatteryTempC: Float = 0f,
    var terminatedByCrash: Boolean = false,
    var sessionTags: SessionTags = SessionTags(),
    var totalEventBookmarks: Int = 0,
    var recordedWarnings: MutableList<String> = mutableListOf()
) {
    fun toJson(): String {
        val json = JSONObject()
        json.put("sessionId", sessionId)
        json.put("startTimeWallMs", startTimeWallMs)
        json.put("startTimeIso", formatIso(startTimeWallMs))
        json.put("startTimeMonotonicNs", startTimeMonotonicNs)

        stopTimeWallMs?.let {
            json.put("stopTimeWallMs", it)
            json.put("stopTimeIso", formatIso(it))
            json.put("durationMs", it - startTimeWallMs)
        }
        stopTimeMonotonicNs?.let {
            json.put("stopTimeMonotonicNs", it)
        }

        val deviceObj = JSONObject()
        deviceObj.put("manufacturer", Build.MANUFACTURER)
        deviceObj.put("model", Build.MODEL)
        deviceObj.put("device", Build.DEVICE)
        deviceObj.put("sdkInt", Build.VERSION.SDK_INT)
        json.put("device", deviceObj)

        val radarObj = JSONObject()
        radarObj.put("sensor", "TI AWR1843BOOST")
        radarObj.put("baudRateDataPort", 3125000)
        radarObj.put("baudRateCliPort", 115200)
        radarObj.put("totalFrames", totalRadarFrames)
        radarObj.put("totalBytes", totalRadarBytes)
        radarObj.put("salvagedFrames", totalRadarSalvagedFrames)
        radarObj.put("sequenceDrops", totalRadarSequenceDrops)
        radarObj.put("queueDrops", totalRadarQueueDrops)
        json.put("radar", radarObj)

        val healthObj = JSONObject()
        healthObj.put("peakThermalSeverity", peakThermalSeverity)
        if (peakBatteryTempC > 0f) {
            healthObj.put("peakBatteryTempC", peakBatteryTempC.toDouble())
        }
        healthObj.put("terminatedByCrash", terminatedByCrash)
        if (recordedWarnings.isNotEmpty()) {
            val warnArr = JSONArray()
            recordedWarnings.forEach { warnArr.put(it) }
            healthObj.put("warnings", warnArr)
        }
        json.put("systemHealth", healthObj)
        json.put("sessionTags", sessionTags.toJson())
        json.put("bookmarksCount", totalEventBookmarks)

        val gnssObj = JSONObject()
        gnssObj.put("sensor", "Android GNSS Location Provider")
        gnssObj.put("totalFixes", totalGnssFixes)
        json.put("gnss", gnssObj)

        val cameraObj = JSONObject()
        cameraObj.put("sensor", "Android Camera Video Encoder (H.264)")
        cameraObj.put("totalFrames", totalCameraFrames)
        mp4IntegrityValid?.let { cameraObj.put("mp4Valid", it) }
        json.put("camera", cameraObj)

        val imuObj = JSONObject()
        imuObj.put("sensor", "STMicroelectronics LSM6DSL + Android Fusion")
        imuObj.put("totalFrames", totalImuFrames)
        imuObj.put("droppedFrames", totalImuDroppedFrames)
        json.put("imu", imuObj)

        val streamsArray = JSONArray()
        // If radar frames or bytes were recorded (or files exist), register radar streams
        if (totalRadarFrames > 0 || totalRadarBytes > 0 || File(radarDir, "radar_frames.bin").exists()) {
            streamsArray.put("radar/radar_frames.bin")
            streamsArray.put("radar/radar_raw_stream.bin")
        }
        if (totalGnssFixes > 0 || File(gnssDir, "gnss_fixes.csv").exists()) {
            streamsArray.put("gnss/gnss_fixes.csv")
        }
        val legacyCamCsv = File(cameraDir, "camera_frames.csv")
        if (totalCameraFrames > 0 || File(cameraDir, "camera_video.mp4").exists() || legacyCamCsv.exists()) {
            streamsArray.put("camera/camera_video.mp4")
            if (legacyCamCsv.exists()) {
                streamsArray.put("camera/camera_frames.csv")
            }
        }
        val imuBin = File(imuDir, "imu_frames.bin")
        val imuCsv = File(imuDir, "imu_frames.csv")
        if (imuBin.exists() || (totalImuFrames > 0 && !imuCsv.exists())) {
            streamsArray.put("imu/imu_frames.bin")
        } else if (imuCsv.exists()) {
            streamsArray.put("imu/imu_frames.csv")
        }
        val keyframesFile = File(syncDir, "sync_keyframes.csv")
        if (keyframesFile.exists() && keyframesFile.length() > 0L) {
            streamsArray.put("sync/sync_keyframes.csv")
        }
        val canFiles = canDir.listFiles { _, name -> name.endsWith(".mf4", ignoreCase = true) }
        if (!canFiles.isNullOrEmpty() || canSyncStatus != null) {
            val canObj = JSONObject()
            canObj.put("sensor", "CSS Electronics CANedge2")
            canObj.put("totalFiles", canFiles?.size ?: 0)
            if (canSyncStatus != null) canObj.put("syncStatus", canSyncStatus)
            if (canClockOffsetMs != null) canObj.put("clockOffsetMs", canClockOffsetMs)
            json.put("can", canObj)
            canFiles?.forEach { cf ->
                streamsArray.put("can/${cf.name}")
            }
        }
        val timelineFile = File(sessionDir, "session_timeline.csv")
        if (timelineFile.exists()) {
            streamsArray.put("session_timeline.csv")
        }
        val debugLogFile = File(sessionDir, "session_debug.log")
        if (debugLogFile.exists()) {
            streamsArray.put("session_debug.log")
        }
        json.put("activeStreams", streamsArray)

        crossSensorSyncJson?.let {
            json.put("crossSensorSync", it)
        }

        return json.toString(2)
    }

    companion object {
        fun formatIso(epochMs: Long): String {
            val sdf = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSSXXX", Locale.US)
            return sdf.format(Date(epochMs))
        }
    }
}
