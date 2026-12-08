# Phase 1 Implementation Plan — Production Non-Blocking Vehicle Detector & Cockpit Integration

> **Plan ID:** `124` (implements Phase 1 of [Spec 122](122_spec_on_device_vision_ipm_sensor_fusion.md))  
> **Branch:** `Vision`  
> **Depends On:** Phase 0 Finalized Winner — **`YOLOv8n FP16 (GPU v2)`** (`63.4–65.4 ms`, `~7 FPS` @ `10 Hz` target, `5–10 FPS` stability envelope on `SM-M325F`)  
> **Status:** Ready for Approval — Phase 0 Finalized (`YOLOv8n FP16 GPU v2`, `conf = 0.40f`)  

---

## 1. Goal Description

Promote the Phase 0 benchmarked Vision pipeline into a **production, cockpit-wide, non-blocking live vehicle detector** usable across `SBS`, `Fullscreen Camera`, `Fullscreen SBS`, and `Camera` views — including **concurrent operation during 30 FPS H.264 `MediaRecorder` sessions** — while strictly preserving RoadSense's zero-interference guarantees:

1. **Zero Overhead When OFF:** Default `OFF` on cold launch; no 3rd Camera2 `ImageReader` surface attached, no TFLite interpreter loaded, and `0` Compose wakeups on `SBS` / `Camera` / `Fullscreen` views.
2. **Zero-Drop Concurrent Recording (`>= 29.5 FPS` MP4, `0` Radar UART drops):** Support 3-surface Camera2 capture (`Preview` + `MediaRecorder` + `640×360 YUV_420_888`) when Vision is armed before recording, with **soft-pause** mid-recording toggles so `CameraCaptureSession` is never restarted while recording.
3. **Thermal & Scheduler Self-Preservation:** Persist the winning Phase 0 model + delegate in `AppPreferences`, keep `Vision-Grab` / `Vision-Infer` at `THREAD_PRIORITY_BACKGROUND` (strictly below Radar `URGENT_AUDIO` and Camera `URGENT_DISPLAY`), and enforce `ThermalMonitor` `10 Hz -> 5 Hz` (`LIGHT`) and auto-pause (`MODERATE` / `>= 43.0°C`).

---

## 2. User Review Required

> [!IMPORTANT]
> **Mid-Recording Toggle Policy (Protects MP4 Integrity):**
> * If **AI Vision is ON before tapping Record**, Camera2 configures all 3 surfaces (`Preview` + `MediaRecorder` + `VisionFrameTap`) atomically. Toggling AI Vision **OFF / ON** during that recording uses **soft-pause** (instant `image.close()` drain, `0%` CPU inference, `0` session restarts).
> * If **AI Vision is OFF when tapping Record**, Camera2 binds only 2 surfaces (`0%` HAL overhead). Tapping AI Vision ON mid-recording will **not** restart the Camera2 session (which would break `MediaRecorder`); instead it shows a brief non-blocking status banner: `"Enable AI Vision before REC to protect MP4"`.

> [!NOTE]
> **Phase 0 Winner Locked In (`D-18`):**
> * `DEFAULT_VISION_MODEL = VisionModelSpec.YOLOV8N_FP16` (`models/yolov8n_fp16.tflite`)
> * `DEFAULT_VISION_DELEGATE = VisionDelegateMode.GPU_DELEGATE_V2` (`OpenCL FP16` + shader cache)
> * `DEFAULT_VISION_CONF_THRESHOLD = 0.40f`
> * Expected cadence on `SM-M325F`: **`5–10 FPS`** (`63–65 ms` total at `10 Hz` nominal / `5 Hz` thermally throttled), with `MobileNetV3-SSD (XNNPACK 4T)` retained in the `Vision` card as CPU fallback.

---

## 3. Open Questions

1. **Overlay Coexistence With Radar HUD:** When both **Radar HUD** (`ViewfinderRadarOverlay`) and **AI Vision** (`VisionDetectionOverlay`) are ON simultaneously in `SBS` / `Fullscreen Camera`, do you want Vision bounding boxes drawn **behind** Radar lollipops (recommended so Radar distance/FCW badges remain unobstructed) or **on top**?
2. **Off-Tab Behavior While Recording:** When AI Vision is ON during an active recording and you switch to a non-camera tab (e.g., `Radar` or `Chart`), should Phase 1 **soft-pause** Vision inference until you return to a camera tab (saves thermal budget in Phase 1 since `vision_tracks.csv` logging doesn't start until Phase 4), or keep running in the background?

---

## 4. Architecture & Lifecycle State Machine

```mermaid
stateDiagram-v2
    [*] --> OFF: Cold Launch (Default)
    OFF --> ACTIVE_IDLE: User toggles AI Vision ON (not recording)
    ACTIVE_IDLE --> OFF: User toggles AI Vision OFF (detaches 3rd Surface)
    ACTIVE_IDLE --> SOFT_PAUSED_OFFTAB: User switches to non-camera tab (not recording)
    SOFT_PAUSED_OFFTAB --> ACTIVE_IDLE: Returns to Camera / SBS / Vision / Fullscreen
    ACTIVE_IDLE --> ACTIVE_RECORDING: User starts Recording (3-surface session)
    ACTIVE_RECORDING --> SOFT_PAUSED_REC: User toggles AI Vision OFF mid-recording (0 session restarts)
    SOFT_PAUSED_REC --> ACTIVE_RECORDING: User toggles AI Vision ON mid-recording (0 session restarts)
    ACTIVE_RECORDING --> THERMAL_PAUSED: Thermal >= MODERATE or >= 43°C
    THERMAL_PAUSED --> ACTIVE_RECORDING: Thermal cools below threshold
    ACTIVE_RECORDING --> ACTIVE_IDLE: Recording stops
    SOFT_PAUSED_REC --> OFF: Recording stops (detaches 3rd Surface cleanly)
```

---

## 5. Proposed Changes

### 5.1 Persistent Vision Preferences (`storage/AppPreferences.kt`)

#### [MODIFY] `AppPreferences.kt`
Persist winning model, delegate, and confidence threshold across app restarts (`isVisionEnabled` is **never** persisted so endurance drives always boot `OFF`):
```kotlin
private const val KEY_VISION_MODEL = "vision_selected_model"
private const val KEY_VISION_DELEGATE = "vision_selected_delegate"
private const val KEY_VISION_CONF_THRESHOLD = "vision_conf_threshold"

var visionModelSpec: VisionModelSpec
    get() = prefs.getString(KEY_VISION_MODEL, DEFAULT_VISION_MODEL.name)?.let {
        runCatching { VisionModelSpec.valueOf(it) }.getOrDefault(DEFAULT_VISION_MODEL)
    } ?: DEFAULT_VISION_MODEL
    set(value) = prefs.edit().putString(KEY_VISION_MODEL, value.name).apply()

var visionDelegateMode: VisionDelegateMode
    get() = prefs.getString(KEY_VISION_DELEGATE, DEFAULT_VISION_DELEGATE.name)?.let {
        runCatching { VisionDelegateMode.valueOf(it) }.getOrDefault(DEFAULT_VISION_DELEGATE)
    } ?: DEFAULT_VISION_DELEGATE
    set(value) = prefs.edit().putString(KEY_VISION_DELEGATE, value.name).apply()

var visionConfidenceThreshold: Float
    get() = prefs.getFloat(KEY_VISION_CONF_THRESHOLD, 0.40f).coerceIn(0.15f, 0.85f)
    set(value) = prefs.edit().putFloat(KEY_VISION_CONF_THRESHOLD, value.coerceIn(0.15f, 0.85f)).apply()
```

---

### 5.2 Camera2 3-Surface Capability & Lens-Switch Hook (`camera/CameraEngine.kt`)

#### [MODIFY] `CameraEngine.kt`
1. **Hardware-Level 3-Surface Capability Check:**
   Add `supportsConcurrentVisionRecording(): Boolean` checking `CameraCharacteristics.INFO_SUPPORTED_HARDWARE_LEVEL` (`LEVEL_3`, `FULL`, or `LIMITED` all guarantee `PRIV + PRIV + YUV(<=640x480)` in Camera2; only `LEGACY` is disallowed for 3-surface recording).
2. **Recording-Active Query & Lens Switch Callback:**
   * Expose `val isVideoRecordingActive: Boolean get() = isRecordingVideo || isPendingVideoRecording`.
   * Add `var onCameraSelectionChangedListener: (() -> Unit)? = null`, invoked in `selectCamera(...)` so `VisionPipelineController` re-queries `querySupportedVisionTapSize()` if the user switches between Main Wide and Ultra-Wide lenses.
3. **Graceful 3-Surface Fallback on `onConfigureFailed`:**
   * If `createCaptureSession()` receives `onConfigureFailed` while `visionAnalysisSurface != null`, automatically drop `visionAnalysisSurface = null`, log a warning, notify `onVisionSurfaceRejectedListener`, and retry `createCaptureSession()` with 2 surfaces so `MediaRecorder` / Preview **never** fails to start due to a vendor HAL surface-budget quirk.

---

### 5.3 Production Lifecycle, Soft-Pause & Health Telemetry (`vision/`)

#### [MODIFY] `VisionModels.kt`
Add `isSoftPaused: Boolean = false`, `softPauseReason: String? = null`, and `isConcurrentRecordingSupported: Boolean = true` to `VisionUiState`.

#### [MODIFY] `VisionPipelineController.kt`
1. **Constructor Initialization from `AppPreferences`:** Load persisted `visionModelSpec`, `visionDelegateMode`, and `visionConfidenceThreshold`; persist changes whenever updated.
2. **Zero-Restart Soft-Pause State Machine:**
   * Separate `isSurfaceAttached` (Camera2 surface lifecycle) from `isInferenceRequested` (user ON/OFF) and `isViewportVisible` (whether a camera-bearing UI is currently active).
   * `VisionFrameTap.isPausedProvider` evaluates:
     ```kotlin
     currentThermalMode == VisionThermalMode.PAUSED_HOT ||
         !isInferenceRequested ||
         !isViewportVisible
     ```
   * When `setEnabled(false)` is called **while `cameraEngine.isVideoRecordingActive == true`**:
     * Sets `isInferenceRequested = false` (immediate soft-pause: `0%` inference CPU, `_latestResult.value = null`, **no** `CameraCaptureSession` restart!).
     * Schedules automatic full teardown (`setVisionAnalysisSurface(null)` + `ImageReader.close()` + `detector.close()`) via `onRecordingStopped()` once recording ends.
   * When `setEnabled(true)` is called **while `cameraEngine.isVideoRecordingActive == true`**:
     * If `isSurfaceAttached == true`, immediately clears soft-pause (`isInferenceRequested = true`, `0` restarts!).
     * If `isSurfaceAttached == false`, sets non-blocking `errorMessage = "Enable AI Vision before REC to protect MP4"` without disturbing `CameraCaptureSession`.
3. **10-Second `[VISION_HEALTH]` Flight Recorder Telemetry:**
   * While active, emit a compact `AppLogger.i("VisionHealth", ...)` line every 10 seconds reporting `model`, `delegate`, `fps`, `meanMs`, `p95Ms`, `droppedBusy`, `thermalMode`, `batteryTempC`, and `recordingConcurrent` so post-drive audits can verify zero interference.

---

### 5.4 ViewModel Integration (`ui/RadarViewModel.kt`)

#### [MODIFY] `RadarViewModel.kt`
1. Pass `appPreferences` into `VisionPipelineController(application, cameraEngine, appPreferences)`.
2. Hook `cameraEngine.onCameraSelectionChangedListener` -> `visionController.onCameraLensChanged()`.
3. Hook `stopSessionRecording()` completion -> `visionController.onRecordingStopped()` (cleanly tears down any soft-paused 3rd surface after `MediaRecorder.stop()` finishes).
4. Replace `onVisionTabActiveChanged(active)` with `onCameraViewportActiveChanged(hasActiveCameraView: Boolean)` so Vision stays alive seamlessly across `Vision`, `Camera`, `SBS`, `Fullscreen Camera`, and `Fullscreen SBS`, and soft-pauses automatically on non-camera tabs (`Radar`, `GNSS`, `IMU`, `CANedge`, `Chart`, `Storage`).
5. Add `toggleVisionEnabled()` convenience helper for cockpit toggle chips.

---

### 5.5 Cockpit-Wide `"AI Vision"` Toggle & Isolated Overlays (`ui/`)

#### [MODIFY] `VisionDetectionOverlay.kt`
* Add `showHudPill: Boolean = true` parameter and a compact `compactHud: Boolean = false` option (`"AI: 8.2 FPS (24ms) | 3 obj"` matching Spec 122 §5.1) so `SBS` / `Fullscreen` overlays stay clean without colliding with existing Radar/Camera badges.
* Create an isolated leaf composable `IsolatedVisionDetectionOverlay(viewModel: RadarViewModel, showHudPill: Boolean, compactHud: Boolean, modifier: Modifier)`:
  * Collects `viewModel.visionUiState` (or only `isEnabled` via `distinctUntilChanged`) and **only** collects `viewModel.latestVisionResult` when `isEnabled == true` — guaranteeing **0 Compose wakeups when AI Vision is OFF**.

#### [MODIFY] `SbsDashboardCard.kt`
* **Header Row 2:** Add compact `"AI ON" / "AI OFF"` (or `"AI THRM"` when thermally paused) chip right next to `"HUD ON" / "HUD OFF"`, strictly following `GEMINI.md` §5.6 (`maxLines = 1`, `softWrap = false`).
* **Viewfinder Box:** Mount `IsolatedVisionDetectionOverlay(viewModel, showHudPill = true, compactHud = true, modifier = Modifier.fillMaxSize())` layered cleanly with `ViewfinderRadarOverlay`.

#### [MODIFY] `FullscreenCameraPreview.kt`
* **Top Action Pill:** Add `"AI"` `FilterChip` next to `"HUD"` / `"Arcs"` / `"Nudge"` (single-line, `maxLines = 1, softWrap = false`).
* **Overlay Stack:** Mount `IsolatedVisionDetectionOverlay(viewModel, showHudPill = true, compactHud = true, modifier = Modifier.aspectRatio(cameraAspect))` layered with `FullscreenRadarOverlay`.

#### [MODIFY] `FullscreenSbsPreview.kt`
* **Floating Top Pill:** Add `"AI"` toggle pill next to `"HUD"`.
* **`FullscreenSbsCameraPane`:** Mount `IsolatedVisionDetectionOverlay(viewModel, showHudPill = true, compactHud = true, modifier = Modifier.fillMaxSize())`.

#### [MODIFY] `CameraDashboardCard.kt`
* Mount `IsolatedVisionDetectionOverlay` inside both Landscape and Portrait viewfinders when active, and add a compact `"AI Vision"` toggle button/chip in the controls pane.

#### [MODIFY] `MainActivity.kt`
* Drive `viewModel.onCameraViewportActiveChanged(viewportState.isActive)` from `LaunchedEffect(isActiveViewport)` so Vision automatically soft-pauses when the persistent camera viewport is parked (`1×1` on non-camera tabs) and resumes seamlessly on any camera-bearing tab or fullscreen mode.

---

## 6. Verification Plan

### 6.1 Automated Tests (Executed by Agent)
1. **New JVM Unit Tests under `app/src/test/java/com/bajajauto/roadsense/vision/`:**
   * `VisionLifecycleStateMachineTest.kt`: Verifies:
     * Cold launch defaults to `isEnabled = false`.
     * Mid-recording OFF -> soft-pause (`0` surface detaches), mid-recording ON -> instant resume (`0` restarts), recording stop -> full surface detach.
     * Mid-recording ON when armed OFF -> rejected safely with user message, `0` restarts.
     * Non-camera tab -> soft-pause, return to camera tab -> resume.
     * `onConfigureFailed` 3-surface rejection -> falls back to 2 surfaces cleanly.
   * Update existing Vision tests for any signature changes.
2. **Run Full JVM Test Suite & Debug Build:**
   ```powershell
   $env:JAVA_HOME = "C:\Users\rakadu1.AHEAD\Android_Studio\android-studio-quail4-windows\android-studio\jbr"
   ./gradlew testDebugUnitTest "-Dorg.gradle.java.home=$env:JAVA_HOME"
   ./gradlew assembleDebug "-Dorg.gradle.java.home=$env:JAVA_HOME"
   ```

### 6.2 Manual On-Device Verification (`SM-M325F`, Executed by User)
1. **Zero-Interference Gate (AI Vision OFF):**
   * Launch app -> verify AI Vision is OFF by default.
   * Record a 2-minute session on `SBS` with Radar + Camera -> verify `>= 29.5 FPS` MP4, `0` Radar UART drops, and `0` `FrameMetrics` regression vs `main`.
2. **Concurrent Recording Gate (AI Vision ON):**
   * Enable `"AI ON"` in `SBS` (or `Fullscreen Camera`) -> verify live bounding boxes and HUD pill (`<= 30 ms`).
   * Start a 3-minute recording with Radar + IMU + Camera + AI Vision ON -> toggle `"AI OFF"` and `"AI ON"` mid-recording -> stop recording.
   * Verify: `0` MP4 glitches/restarts, `>= 29.5 FPS` final MP4, `0` Radar UART drops, and `[VISION_HEALTH]` logs present in `session_debug.log`.
3. **Thermal & Tab-Switch Resilience:**
   * Switch `SBS` -> `Fullscreen SBS` -> `Camera` -> `Radar` -> `SBS` while AI Vision is ON: verify zero camera restarts, soft-pause on `Radar`, and instant resume on `SBS`.
