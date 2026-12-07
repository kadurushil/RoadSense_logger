# Plan 121: Deferred Disk-Writer Drain (`P0-4`) & Service/App Lifecycle Guards (`P0-5`)

> **Status:** Draft — Pending User Review & Approval  
> **Follow-up To:** `intel/Implementations/06_UI_AND_PERFORMANCE/120_plan_logger_reliability_hardening.md`

---

## Plain-English Summary: What Are These Two Issues?

### 1. Why `SESSION:STOP` Was Missing in Your `14:16:42` Test Log (`P0-4`)

Right now, RoadSense uses background "shipping trucks" (worker threads) to write CSV rows (`session_timeline.csv`, `sync_keyframes.csv`, `gnss_fixes.csv`, `radar_frames.bin`) so the camera and radar never stall waiting for flash storage.

**What goes wrong when you tap STOP:**
1. **Throwing away items already in the truck (`SESSION:STOP` dropped):**
   When you tap STOP, `SessionManager` puts a `"SESSION,STOP"` ticket onto the timeline truck's queue, and **immediately flips the `"CLOSED"` sign (`isWriterActive = false`)**. A millisecond later, when the background truck reaches that `"SESSION,STOP"` ticket, it checks the `"CLOSED"` sign, says *"oh, we're closed!"*, and throws the `"SESSION,STOP"` row away! That's literally why `session_20261207_141642` had `SESSION:START = 1` and `SESSION:STOP = 0`.
2. **Walking away before the truck finishes unloading:**
   `stop()` returns right away *before* the background worker finishes flushing its 16–32 KB memory buffer to disk. That creates two risks:
   - `SessionSyncAuditor` starts reading `session_timeline.csv` / `sync_keyframes.csv` to grade the drive **while the last few rows are still sitting in memory** (not yet in the file).
   - If you tap **STOP** and immediately tap **REC** again (back-to-back runs), the *new* session opens a new file writer, and the *old* session's delayed stop task can run late and **close the new session's file handle**.
   - In `RadarSessionRecorder`, `framesRecorded` is read on the main/caller thread before trailing packets in the queue finish writing, so `session_metadata.json` can slightly undercount the last 1–2 frames.

**How we fix it (in plain English):**
- **Accept vs Drain rule:** Only check the `"OPEN"` sign *before putting a row on the queue*. Anything already on the queue **must be written to disk** before the worker closes the file — so `SESSION:STOP` is never dropped.
- **Brief wait on STOP (`CountDownLatch`, ~10–30 ms):** When you tap STOP (which already runs on a background IO coroutine, never freezing the UI!), `stop()` waits briefly until the writer finishes flushing and closing the old file. This guarantees every single row is on disk before `SessionSyncAuditor` grades the drive or a new back-to-back recording begins.

---

### 2. Why App / Background Service Guards Still Matter (`P0-5`)

Even on a dedicated windshield mount with screen on, Android can interrupt a long drive in a few specific ways:
1. **Fake "Recording Active" Notification (`START_STICKY`):** If Android kills RoadSense in the background (low memory), returning `START_STICKY` makes Android restart `RecordingForegroundService` by itself with an empty intent (`intent == null`) and display `"Recording Active (Session: active_session)"` — even though Camera, Radar, IMU, and ViewModel are all dead.
2. **Swiping Away / Pressing Back by Mistake:**
   - One accidental Back swipe/tap on the phone side immediately exits `MainActivity`, killing `RadarViewModel.onCleared()` while `MediaRecorder.stop()` and disk flushes haven't finished synchronously — risking an unclosed MP4.
   - Swiping the app out of Recents doesn't trigger `RecordingForegroundService.onTaskRemoved()` to cleanly save and stop the active recording before the process dies.
3. **4-Hour WakeLock Timeout:** On drives longer than 4 hours, `MAX_WAKELOCK_TIMEOUT_MS` silently expires without renewing itself.

**How we fix it (in plain English):**
- **No zombie notifications:** If Android restarts the service with `intent == null`, stop immediately and don't show a fake active notification.
- **Accidental Back-press guard:** While recording is active, pressing Back pops a tiny *"Recording Active — Stop & Save or Stay?"* dialog instead of abruptly closing the app.
- **`onTaskRemoved()` + Clean Exit Flush:** If the app is swiped away or destroyed while recording, run a bounded 2-second synchronous stop/flush so `camera_video.mp4` gets its `moov` atom written safely.
- **WakeLock auto-renewal:** Acquire WakeLock for 1 hour and renew it every 30 minutes while a recording is active.

---

## Phased Technical Plan

### Phase A — Deterministic Disk-Writer Drain (`P0-4`)

1. **`recording/SessionTimelineWriter.kt`:**
   - Keep `if (!isWriterActive) return` at enqueue time on the caller thread, but **remove** the inner `if (!isWriterActive) return@execute` check inside the worker lambda so already-queued events (including `SESSION,STOP`) are always written before close.
   - Run `flush()` + `fos.fd.sync()` + `close()` on the executor and await a bounded `CountDownLatch(1)` (`2000 ms`) in `stop()`.
2. **`sync/SyncKeyframeWriter.kt`, `recording/GnssSessionRecorder.kt`, `recording/CameraSessionRecorder.kt`:**
   - Apply the same **accept-at-caller / drain-all-queued-tasks** pattern + bounded `CountDownLatch` in `stop()` / `stopRecording()`.
   - Snapshot writer handles safely inside executor lambdas so a delayed stop can never close a new back-to-back session's writer.
3. **`recording/RadarSessionRecorder.kt`:**
   - Remove the inner `if (!isRecordingActive) return@enqueueWriteTask` drop-guard so trailing queued UART chunks/frames flush cleanly before `stopSession()` closes the stream.
   - Snapshot `framesRecorded` and `rawBytesRecorded` **inside** the executor close lambda *after* all queued write tasks complete, then update `session.totalRadarFrames`, `session.totalRadarBytes`, and `sessionManager.closeSessionFiles(session)`.
4. **`recording/SessionManager.kt`:**
   - Ensure `closeSessionFiles()` waits for `timelineWriter.stop()` drain **before** `writeMetadata()` and **before** launching `runDeferredSessionAudit()`.
5. **New Unit Test (`SessionWriterDrainTest.kt`):**
   - Verify `SessionTimelineWriter` persists trailing `SESSION,STOP` rows 100% of the time and back-to-back `stop()` -> `start()` never collides.

---

### Phase B — Service & Activity Lifecycle Guards (`P0-5`) + Stale Camera Error Cleanup

1. **`recording/RecordingForegroundService.kt`:**
   - Guard `if (intent == null)` in `onStartCommand`: log warning, `stopForegroundSafely()`, `stopSelf()`, return `START_NOT_STICKY`.
   - Switch normal recording start return from `START_STICKY` to `START_NOT_STICKY` and package-scope intent actions.
   - Add `onEmergencyFlushRequested: (() -> Unit)?` callback and override `onTaskRemoved(rootIntent)` to run a clean emergency save before service stop.
   - Renew `PARTIAL_WAKE_LOCK` every 30 minutes (1-hour rolling window) instead of expiring silently after 4 hours.
2. **`ui/RadarViewModel.kt`:**
   - Wire `RecordingForegroundService.onEmergencyFlushRequested = { emergencyFlushActiveSession() }`.
   - In `onCleared()`, call `emergencyFlushActiveSession()` *before* `release()` if a recording is active.
3. **`ui/MainActivity.kt`:**
   - Add Compose `BackHandler(enabled = isRecordingOrWarming)` showing a `"Recording Active — Stop & Save / Cancel"` confirmation dialog instead of exiting on accidental back press.
4. **Bonus Polish (`camera/CameraEngine.kt`):**
   - In `createCaptureSession()` `onConfigured`, ignore `IllegalStateException` if `session !== captureSession || sessionGen != captureSessionGeneration` so superseded sessions during rapid preview resizes don't emit a false `[ERROR]` in `session_debug.log`.

---

## Codebase Change Summary

| Phase | Files Touched | Summary |
| :---: | :--- | :--- |
| **Phase A (`P0-4`)** | `SessionTimelineWriter.kt`, `SyncKeyframeWriter.kt`, `GnssSessionRecorder.kt`, `CameraSessionRecorder.kt`, `RadarSessionRecorder.kt`, `SessionManager.kt`, **new** `SessionWriterDrainTest.kt` | Remove worker-side drop guard, flush + `fd.sync()` + await `CountDownLatch` on `stop()`, snapshot radar counts post-drain, guarantee `SESSION:STOP` persistence and race-free back-to-back recordings |
| **Phase B (`P0-5`)** | `RecordingForegroundService.kt`, `RadarViewModel.kt`, `MainActivity.kt`, `CameraEngine.kt` | `START_NOT_STICKY` + null-intent guard, `onTaskRemoved()` flush hook, 30-min WakeLock renewal, `BackHandler` exit confirmation, `onCleared()` active session save, suppress false superseded-session resize error log |

---

## Verification Plan

1. `./gradlew --no-daemon testDebugUnitTest assembleDebug` — including new `SessionWriterDrainTest` (verify `SESSION,STOP` never dropped and rapid back-to-back sessions never collide).
2. **On-Device Check after build/install:**
   - Record a short session -> verify `SESSION:STOP` now appears in `session_timeline.csv` (`[7/8] TIMELINE SYNCHRONIZATION INDEX` shows `SESSION:STOP: 1`).
   - Tap STOP and immediately tap REC within 1 s -> verify both sessions save cleanly with valid MP4s and `GOLD` sync.
   - Tap Back button mid-recording -> verify confirmation dialog blocks accidental exit.
