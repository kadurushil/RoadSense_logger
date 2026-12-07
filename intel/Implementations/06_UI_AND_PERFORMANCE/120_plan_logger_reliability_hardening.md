# RoadSense Logger Reliability Hardening — Phased Implementation Plan

> **Status:** Approved Scope — Broken into 4 Incremental Phases for Step-by-Step Verification  
> **Deferred / Dropped per User Review:**
> - **Deferred:** `P0-4` (blocking `CountDownLatch` drain across all disk writers), `P0-5` (`onTaskRemoved` / `START_NOT_STICKY` / `BackHandler` / WakeLock renewal)
> - **Dropped:** `P3-1` (10-min MP4 chunking — single `camera_video.mp4` retained)

---

## Phase Overview

| Phase | Focus | Key Deliverables | Verification Gate |
| :---: | :--- | :--- | :--- |
| **Phase 1** | **Camera & MP4 Safety (`P0-1`, `P0-2`)** | Safe `stopRepeating()` before `mediaRecorder.stop()`, `VideoStopResult` error propagation, 3.5 GB `setMaxFileSize` clean stop + UI warning, mid-drive HAL `onDisconnected`/`onError`/`onConfigureFailed`/`start()` failure handling | `./gradlew --no-daemon testDebugUnitTest` + `assembleDebug` |
| **Phase 2** | **Fast MP4 & Audit Integrity (`P0-3`, `P2-2`, `P2-3`)** | Fast `MediaExtractor` MP4 check in `SessionSyncAuditor`, fast PyAV/`moov` check in `session_health_check.py`, `GOLD` gates, hold-on-warning `PostDriveSummaryOverlay`, CANedge2 post-drive FGS `dataSync` mode | Unit tests + `pytest` on `session_health_check.py` |
| **Phase 3** | **Thermal, Battery & Live Watchdog (`P1-1`, `P1-2`)** | Battery `≤ 6%` (warn `≤ 15%`) & Thermal `CRITICAL`/`≥ 48°C` (warn `SEVERE`/`≥ 45°C`) graceful auto-stop, `RecordingHealthWatchdog` (3s stall), `LoggerAlertFeedback` (`ToneGenerator` chime), `IOException` escalation on all 5 writers, unified live alert banner | New `RecordingHealthWatchdogTest` + `ThermalMonitorTest` |
| **Phase 4** | **Durability, Storage & Smart Preflight (`P1-3`, `P1-4`, `P2-1`)** | Background-only 5s CSV flush (2s GNSS, zero main-thread blocking), atomic `.tmp` + `fd.sync()` metadata writes, startup orphan-session scan, fail-safe `StorageGuard`, `≤ 6%` battery preflight discourage/block + smart auto-prompt | `StorageGuardTest`, `SensorReadinessEvaluatorTest`, orphan-scan test |

---

## Phase 1 — Camera & MP4 Safety (`P0-1`, `P0-2`)

**Goal:** Eliminate silent MP4 truncation, stop-race `-1007` failures, and undetected mid-drive Camera HAL disconnects.

### Changes
1. **`app/src/main/java/com/bajajauto/roadsense/camera/CameraEngine.kt`:**
   - Add `data class VideoStopResult(val framesLogged: Long, val stopSucceeded: Boolean, val errorMessage: String?)`.
   - In `setupMediaRecorder()`: set `setMaxFileSize(3_500_000_000L)` (3.5 GB).
   - In `setOnInfoListener`:
     - On `MEDIA_RECORDER_INFO_MAX_FILESIZE_APPROACHING` (`802`): invoke a warning callback (`onRecorderInfoListener`) so UI alerts the user.
     - On `MEDIA_RECORDER_INFO_MAX_FILESIZE_REACHED` (`801`) or `MEDIA_RECORDER_INFO_MAX_DURATION_REACHED` (`800`): invoke `onRecorderErrorListener` with `"Max MP4 size (3.5 GB) reached — stopping & saving cleanly"`.
   - In `stopVideoRecording()`: call `captureSession?.stopRepeating()` (guarded) before `mediaRecorder?.stop()`, return `VideoStopResult` with `stopSucceeded = false` if `stop()` throws.
   - Add `handleMidRecordingCameraFailure(reason: String)` and call it from `CameraDevice.StateCallback.onDisconnected`, `onError`, `onConfigureFailed`, `mediaRecorder?.start()` catch, and `createCaptureSession` catch whenever `isRecordingVideo || isPendingVideoRecording`.
2. **`app/src/main/java/com/bajajauto/roadsense/ui/RadarViewModel.kt`:**
   - Check `VideoStopResult.stopSucceeded` in `stopSessionRecordingInternal()`; if `false`, record a session warning + `CAMERA,RECORDER_STOP_ERROR` timeline event.
   - Surface `onRecorderInfoListener` warning in the live alert banner.

### Check-in after Phase 1
- Run `./gradlew --no-daemon testDebugUnitTest assembleDebug` and review diff before moving to Phase 2.

---

## Phase 2 — Fast MP4 & Audit Integrity (`P0-3`, `P2-2`, `P2-3`)

**Goal:** Ensure neither Android nor PC ever grades a 0-byte or unclosed MP4 as `GOLD`/`PASS`, hold post-drive warnings until acknowledged, and keep CANedge2 post-drive sync alive in background.

### Changes
1. **`app/src/main/java/com/bajajauto/roadsense/recording/SessionSyncAuditor.kt`:**
   - Add `Mp4IntegrityStats(isValid: Boolean, durationSec: Float, width: Int, height: Int, detail: String)` to `AuditResult` (serialized into `crossSensorSync`).
   - Implement fast (<30 ms) `verifyMp4Container()` using `MediaExtractor` (check file > 1 KB, `video/` track present, `KEY_DURATION > 0`, first sample readable, duration within `max(3.0s, 10%)` of timeline camera duration).
   - Add `imuDroppedFrames`, `uartChunksDropped`, and `mp4IntegrityValid` checks to `GOLD` grading; add fast GNSS `gpsFixes` vs `networkFixes` scan.
2. **`app/src/main/java/com/bajajauto/roadsense/recording/SessionInfo.kt`:**
   - Add `totalImuDroppedFrames`, `totalRadarQueueDrops`, and `mp4IntegrityValid` fields.
3. **`app/src/main/java/com/bajajauto/roadsense/ui/components/PostDriveSummaryOverlay.kt`:**
   - Start with `isPaused = (grade != "GOLD" || summary.warnings.isNotEmpty())` so warnings never auto-dismiss after 10 s.
   - Show MP4 & GNSS fix quality details.
4. **`app/src/main/java/com/bajajauto/roadsense/recording/RecordingForegroundService.kt` & `RadarViewModel.kt`:**
   - Add `ACTION_SWITCH_TO_CAN_SYNC` mode (updates notification to `"Syncing CANedge2 (X pending)"`, holds `WifiLock`, auto-stops when `pendingSessionsCount == 0` or after 5-min offline timeout).
5. **`scripts/session_health_check.py`:**
   - Add fast `verify_mp4_integrity()` (PyAV `av.open` stream/duration check, with `ffprobe` / MP4 `moov` atom scan fallback — <50 ms/session so batch runs stay fast).
   - Flag `systemHealth.terminatedByCrash == true` and `can.syncStatus == "PENDING"` in the scorecard.

### Check-in after Phase 2
- Run `./gradlew --no-daemon testDebugUnitTest` and `pytest` on `scripts/tests/`.

---

## Phase 3 — Thermal, Battery & Live Watchdog (`P1-1`, `P1-2`)

**Goal:** Gracefully auto-stop before Samsung kills the camera at `≤ 6%` battery or critical thermals, and alert the driver immediately if any sensor or disk writer fails mid-drive.

### Changes
1. **`app/src/main/java/com/bajajauto/roadsense/diagnostics/ThermalMonitor.kt`:**
   - Add unit-testable `shouldAutoStop(severity, batteryTempC)` helper (`CRITICAL`/`EMERGENCY`/`SHUTDOWN`, or `batteryTempC >= 48.0f` sustained).
2. **New `app/src/main/java/com/bajajauto/roadsense/recording/RecordingHealthWatchdog.kt`:**
   - Pure 1 Hz state machine with 5 s startup grace: triggers `CRITICAL` alert if Camera (`0 fps`), connected Radar (`0 Hz`), or IMU (`0 Hz`) stalls for `≥ 3 s`, and `WARN` if GNSS drops for `≥ 15 s` after lock; resets cleanly on recovery.
3. **New `app/src/main/java/com/bajajauto/roadsense/diagnostics/LoggerAlertFeedback.kt`:**
   - Safe `ToneGenerator(AudioManager.STREAM_NOTIFICATION, 85)` dual-beep + brief vibration with 30 s cooldown.
4. **Disk Writer `IOException` Escalation:**
   - `ImuSessionRecorder.kt`, `RadarSessionRecorder.kt`, `GnssSessionRecorder.kt`, `SessionTimelineWriter.kt`, `SyncKeyframeWriter.kt`: log via `AppLogger.e`, add `onWriteError: ((String, String) -> Unit)?`, stop `ImuSessionRecorder` cleanly on fatal `IOException`, and prevent `RadarSessionRecorder` from overwriting `Error` with `Recording`.
5. **`RadarViewModel.kt` & `MainActivity.kt`:**
   - Check `BatteryManager.EXTRA_PLUGGED` + `EXTRA_LEVEL`: warn at `≤ 15%`, graceful auto-stop at `≤ 6%` (when not charging).
   - Wire 2-stage thermal warn (`SEVERE` / `≥ 45°C`) and auto-stop (`CRITICAL` / `≥ 48°C` for 20 s).
   - Drive `RecordingHealthWatchdog` from the 1 Hz ticker and upgrade `storageAlert` in `MainActivity.kt` to a unified `activeSessionAlert` banner.

### Check-in after Phase 3
- Run `./gradlew --no-daemon testDebugUnitTest` (including new `RecordingHealthWatchdogTest` and `ThermalMonitorTest`).

---

## Phase 4 — Durability, Storage & Smart Preflight (`P1-3`, `P1-4`, `P2-1`)

**Goal:** Minimize crash data loss to ≤5 s on background threads, make metadata atomic, detect unclean prior sessions on boot, and make Preflight honest about battery & sensor errors.

### Changes
1. **Background-Only Periodic CSV Flush (`P1-3`):**
   - `GnssSessionRecorder.kt` (every 2 s), `ImuSessionRecorder.kt`, `SessionTimelineWriter.kt`, `SyncKeyframeWriter.kt` (every 5 s): call `writer.flush()` **strictly inside each writer's own background worker thread** (zero main-thread blocking).
2. **Atomic Metadata & Orphan Scan (`P1-3`):**
   - `SessionManager.kt`: write `session_metadata.json.tmp` + `fd.sync()` + rename; add `detectAndMarkOrphanedSessions()` run on `Dispatchers.IO` at startup.
3. **Fail-Safe `StorageGuard` & Queue Telemetry (`P1-4`):**
   - `StorageGuard.kt`: return `StorageHealth.LOW_WARN` when `freeMb < 0`.
   - `RadarSessionRecorder.kt`: track pending queue depth watermark and log `[DISK_BACKPRESSURE]` if >2,048 queued chunks.
4. **Honest Preflight & Smart Gate (`P2-1`):**
   - `SensorReadinessEvaluator.kt`: add `evaluatePower()` (`RED` at `≤ 6%` or `SEVERE` thermal; `YELLOW` at `≤ 20%` or `MODERATE`) and `evaluatePreflightOverall()` (blocks `FLIGHT READY` on Camera/IMU error or `≤ 6%` battery).
   - `PreflightChecklistOverlay.kt`: discourage/block start at `≤ 6%` battery, add Battery Optimization (`Unrestricted` / tap to open settings) row.
   - `MainActivity.kt`: when `Prompt before REC` is off, auto-open `PreflightChecklistOverlay` only if a core sensor/battery/storage warning is active.

### Check-in after Phase 4
- Run full `./gradlew --no-daemon testDebugUnitTest assembleDebug` + `pytest`, then hand over for on-device testing.
