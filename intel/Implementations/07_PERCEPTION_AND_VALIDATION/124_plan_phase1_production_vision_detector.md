# Phase 1 Implementation Plan — Production Non-Blocking Vehicle Detector & Cockpit Integration

> **Plan ID:** `124` (implements Phase 1 of [Spec 122](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/122_spec_on_device_vision_ipm_sensor_fusion.md))  
> **Branch:** `Vision`  
> **Depends On:** Phase 0 Finalized Winner — **`YOLOv8n FP16 (GPU v2)`** (`63.4–65.4 ms`, `~7 FPS` @ `10 Hz` target, `5–10 FPS` stability envelope on `SM-M325F`)  
> **Status:** Approved & In Implementation — Strict Recording Exclusion + YOLOv8n FP16 (`GPU v2`, `conf = 0.40f`)  
> **Brain Artifact Mirror:** `phase1_implementation_plan.md`

---

## 1. Goal Description

Promote the Phase 0 benchmarked Vision pipeline into a **production, cockpit-wide, non-blocking live vehicle detector** usable across `SBS`, `Fullscreen Camera`, `Fullscreen SBS`, `Camera`, and `Vision` views during **non-logging / live preview scenarios**, while strictly protecting RoadSense's high-value multi-sensor recordings:

1. **Zero Overhead When OFF:** Default `OFF` on cold launch; no 3rd Camera2 `ImageReader` surface attached, no TFLite interpreter loaded, and `0` Compose wakeups on `SBS` / `Camera` / `Fullscreen` views.
2. **Strict Recording Exclusion (Zero Interference Guarantee):** While recording is active (including `WarmingUp`, `Recording`, and `Finalizing`), AI Vision MUST stay **`OFF`** (`isRecordingLocked = true`).
   * If AI Vision is ON when recording starts, `RadarViewModel` automatically forces Vision OFF and detaches the 3rd `ImageReader` surface **before** Camera2 binds recording surfaces (`Preview + MediaRecorder` only).
   * All cockpit AI Vision toggles (`SBS`, `Fullscreen Camera`, `Fullscreen SBS`, `Camera`) and **all controls inside `VisionDashboardCard`** (master toggle, input source, model/delegate pickers, confidence slider, thermal/trace toggles, benchmark/suite buttons) are disabled/greyed out while recording.
   * Recording benchmark overhead profiling is explicitly deferred to a later validation phase.
3. **Behind-Lollipops Overlay Z-Order:** Transparent AI Vision bounding boxes render **behind** Radar HUD lollipops (`ViewfinderRadarOverlay` / `FullscreenRadarOverlay`) so radar distance/FCW markers remain unobstructed.
4. **Non-Recording Off-Tab Soft-Pause & Persistence:** Persist the winning Phase 0 model + delegate + confidence threshold in `AppPreferences`, enforce `ThermalMonitor` `10 Hz -> 5 Hz` (`LIGHT`) and auto-pause (`MODERATE` / `>= 43.0°C`), and soft-pause inference when the user navigates to non-camera tabs while keeping Vision warm for instant resume on camera views.

---

## 2. Finalized Architectural Decisions

> [!IMPORTANT]
> **Strict Recording Exclusion Policy:**
> * During active recording (`isRecordingOrPending`), Camera2 binds **only 2 surfaces** (`Preview` + `MediaRecorder`). AI Vision cannot run, cannot be toggled ON from any screen, and all `VisionDashboardCard` features remain greyed out/disabled (`isRecordingLocked = true`, banner `"AI Vision disabled during active recording"`).
> * Even diagnostic `ACTION_START_VISION_SUITE` ADB broadcasts are ignored while recording is active.

> [!NOTE]
> **Phase 0 Winner Locked In (`D-18`):**
> * `DEFAULT_VISION_MODEL = VisionModelSpec.YOLOV8N_FP16` (`models/yolov8n_fp16.tflite`)
> * `DEFAULT_VISION_DELEGATE = VisionDelegateMode.GPU_DELEGATE_V2` (`OpenCL FP16` + shader cache)
> * `DEFAULT_VISION_CONF_THRESHOLD = 0.40f`
> * Expected cadence on `SM-M325F`: **`5–10 FPS`** (`63–65 ms` total at `10 Hz` nominal / `5 Hz` thermally throttled), with `MobileNetV3-SSD (XNNPACK 4T)` retained in the `Vision` card as CPU fallback.

> [!NOTE]
> **Overlay Layering Decision:**
> * `IsolatedVisionDetectionOverlay` is declared **before** `ViewfinderRadarOverlay` / `FullscreenRadarOverlay` in all camera/SBS stacks so thin bounding boxes always draw behind Radar lollipops.

---

## 3. Architecture & Lifecycle State Machine

```mermaid
stateDiagram-v2
    [*] --> OFF: Cold Launch (Default)
    OFF --> ACTIVE_IDLE: User toggles AI Vision ON (not recording)
    ACTIVE_IDLE --> OFF: User toggles AI Vision OFF (detaches 3rd Surface)
    ACTIVE_IDLE --> SOFT_PAUSED_OFFTAB: User switches to non-camera tab (not recording)
    SOFT_PAUSED_OFFTAB --> ACTIVE_IDLE: Returns to Camera / SBS / Vision / Fullscreen
    ACTIVE_IDLE --> THERMAL_PAUSED: Thermal >= MODERATE or >= 43°C
    THERMAL_PAUSED --> ACTIVE_IDLE: Thermal cools below threshold
    ACTIVE_IDLE --> RECORDING_LOCKED: User starts Recording (forces OFF + detaches Surface)
    SOFT_PAUSED_OFFTAB --> RECORDING_LOCKED: User starts Recording (forces OFF + detaches Surface)
    OFF --> RECORDING_LOCKED: User starts Recording (toggles & Vision card disabled)
    RECORDING_LOCKED --> OFF: Recording stops (controls re-enabled, Vision stays OFF)
```

---

## 4. Proposed Changes

### 4.1 Persistent Vision Preferences (`storage/AppPreferences.kt`)

#### [MODIFY] [AppPreferences.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/storage/AppPreferences.kt)
Persist winning model, delegate, and confidence threshold across app restarts (`isEnabled` is **never** persisted so sessions always cold-boot `OFF`):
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
    get() = prefs.getFloat(KEY_VISION_CONF_THRESHOLD, DEFAULT_VISION_CONF_THRESHOLD).coerceIn(0.15f, 0.85f)
    set(value) = prefs.edit().putFloat(KEY_VISION_CONF_THRESHOLD, value.coerceIn(0.15f, 0.85f)).apply()
```

---

### 4.2 Camera2 Hooks & Safety Fallback (`camera/CameraEngine.kt`)

#### [MODIFY] [CameraEngine.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/camera/CameraEngine.kt)
1. **Hardware-Level Capability Query & Recording State:**
   * Expose `val isVideoRecordingActive: Boolean get() = isRecordingVideo || isPendingVideoRecording`.
   * Add `supportsConcurrentVisionRecording(): Boolean` checking `CameraCharacteristics.INFO_SUPPORTED_HARDWARE_LEVEL != LEGACY` (ready for future benchmark opt-in).
2. **Lens Switch Callback:**
   * Add `var onCameraSelectionChangedListener: (() -> Unit)? = null`, invoked in `selectCamera(...)` so `VisionPipelineController` re-queries `querySupportedVisionTapSize()` if the user switches between Main Wide and Ultra-Wide lenses.
3. **Graceful Multi-Surface Fallback on `onConfigureFailed`:**
   * If `createCaptureSession()` receives `onConfigureFailed` while `visionAnalysisSurface != null`, automatically drop `visionAnalysisSurface = null`, log a warning, notify `onVisionSurfaceRejectedListener`, and retry `createCaptureSession()` with `Preview` only so preview **never** fails to start due to a HAL surface-budget quirk.

---

### 4.3 Production Lifecycle, Recording Lock, Soft-Pause & Health Telemetry (`vision/`)

#### [MODIFY] [VisionModels.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/vision/VisionModels.kt)
Add `val isRecordingLocked: Boolean = false`, `val isSoftPaused: Boolean = false`, and `val softPauseReason: String? = null` to `VisionUiState`.

#### [MODIFY] [VisionPipelineController.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/vision/VisionPipelineController.kt)
1. **Optional `AppPreferences` Initialization:** Accept `appPreferences: AppPreferences? = null`; load persisted `visionModelSpec`, `visionDelegateMode`, and `visionConfidenceThreshold` on init and persist changes whenever updated.
2. **Strict Recording Lock (`onRecordingStateChanged(locked: Boolean)`):**
   * When `locked == true`: immediately force `isRecordingLocked = true`, `stopSuite()`, `stopPipeline()`, clear `_latestResult.value = null`, and mark `isSoftPaused = false`.
   * Reject `setEnabled(true)`, `startBenchmark(...)`, `startTop3Suite(...)`, and `selectInputSource(...)` / reload requests while `isRecordingLocked == true` (setting non-blocking `errorMessage = "AI Vision disabled during active recording"` if invoked).
   * When `locked == false`: clear `isRecordingLocked = false` and clear the lock message; Vision stays `OFF` until the user explicitly turns it back ON.
3. **Non-Recording Off-Tab Soft-Pause:**
   * Track `isViewportVisible: Boolean` (updated by `onCameraViewportActiveChanged(visible: Boolean)`).
   * When `isEnabled && !isRecordingLocked && !isSuiteRunning`: switching away from camera-bearing views (`visible == false`) soft-pauses inference (`isPausedProvider` returns `true`, `isSoftPaused = true`, `softPauseReason = "Off-camera tab (Paused)"`), while switching back (`visible == true`) immediately resumes inference without reinitializing the GPU delegate!
4. **Lens Switch & 10-Second `[VISION_HEALTH]` Telemetry:**
   * Add `onCameraLensChanged()` to cleanly restart `VisionFrameTap` when active on `CAMERA_LIVE` and lens changes.
   * Emit a compact `AppLogger.i("VisionHealth", ...)` line every 10 seconds while active (`model`, `delegate`, `fps`, `meanMs`, `p95Ms`, `droppedBusy`, `thermalMode`, `batteryTempC`).

---

### 4.4 ViewModel & Activity Integration (`ui/RadarViewModel.kt`, `ui/MainActivity.kt`)

#### [MODIFY] [RadarViewModel.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/RadarViewModel.kt)
1. Pass `appPreferences` into `VisionPipelineController(application, cameraEngine, appPreferences)`.
2. Hook `cameraEngine.onCameraSelectionChangedListener = { visionController.onCameraLensChanged() }`.
3. Call `visionController.onRecordingStateChanged(true)` at the very start of `startSessionRecording(...)` (before warmup / `beginSessionRecordingInternal()`) so Vision is forced OFF and the 3rd Camera2 surface is detached prior to `MediaRecorder` setup.
4. Call `visionController.onRecordingStateChanged(false)` in `cancelWarmup()` and `stopSessionRecordingInternal(...)` so Vision unlocks when recording ends (remaining OFF by default).
5. Replace `onVisionTabActiveChanged(active)` with `onCameraViewportActiveChanged(hasActiveCameraView: Boolean)` and add `toggleVisionEnabled()`.

#### [MODIFY] [MainActivity.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/MainActivity.kt)
* Drive `viewModel.onCameraViewportActiveChanged(viewportState.isActive)` from `LaunchedEffect(isActiveViewport)` so Vision automatically soft-pauses when the persistent camera viewport is parked on non-camera tabs and resumes seamlessly on any camera-bearing view (`SBS`, `Camera`, `Vision`, `Fullscreen Camera`, `Fullscreen SBS`).
* Guard `ACTION_START_VISION_SUITE` broadcast receiver so diagnostic automation cannot trigger Vision suites during an active recording.

---

### 4.5 Cockpit-Wide `"AI Vision"` Controls, Recording Lock & Behind-Lollipop Overlays (`ui/`)

#### [MODIFY] [VisionDetectionOverlay.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/VisionDetectionOverlay.kt)
* Update frame-budget color threshold in the HUD pill from `30 ms` to `100 ms` (`<= 100f` green for `>= 10 Hz` target / Phase 0 `63–65 ms` envelope, `> 100f` amber slow) and add `showHudPill: Boolean = true, compactHud: Boolean = false` (`"AI: 7.4 FPS (64ms) | 3 obj"`).
* Add isolated leaf composable `IsolatedVisionDetectionOverlay(viewModel: RadarViewModel, showHudPill: Boolean = true, compactHud: Boolean = false, modifier: Modifier = Modifier)`:
  * Collects `viewModel.visionUiState` (`isEnabled`, `isRecordingLocked`, `isSoftPaused`, `inputSource`) and **only** collects `viewModel.latestVisionResult` when `isEnabled && !isRecordingLocked` — guaranteeing **0 Compose wakeups when AI Vision is OFF or Recording**.

#### [MODIFY] [SbsDashboardCard.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/screens/SbsDashboardCard.kt)
* **Header Row 2:** Add `"AI ON" / "AI OFF"` (or `"AI LOCK"` while recording, `"AI THRM"` when thermally paused) chip next to `"HUD ON" / "HUD OFF"`, disabled when `isRecordingLocked`, following `GEMINI.md` §5.6 (`maxLines = 1`, `softWrap = false`).
* **Viewfinder Box:** Declare `IsolatedVisionDetectionOverlay(viewModel, showHudPill = true, compactHud = true, modifier = Modifier.fillMaxSize())` **before** `ViewfinderRadarOverlay` so bounding boxes draw **behind** Radar lollipops.

#### [MODIFY] [FullscreenCameraPreview.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/FullscreenCameraPreview.kt)
* **Top Action Pill:** Add `"AI"` `FilterChip` next to `"HUD"` / `"Arcs"` / `"Nudge"`, disabled (`enabled = !isRecordingLocked`) and forced unselected when recording.
* **Overlay Stack:** Declare `IsolatedVisionDetectionOverlay(..., modifier = Modifier.aspectRatio(cameraAspect))` **before** `FullscreenRadarOverlay` so bounding boxes draw **behind** Radar lollipops.

#### [MODIFY] [FullscreenSbsPreview.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/FullscreenSbsPreview.kt)
* **Floating Top Pill:** Add `"AI"` toggle `SbsFloatingChip` next to `"HUD"`, disabled when recording (`!isRecordingLocked`).
* **`FullscreenSbsCameraPane`:** Declare `IsolatedVisionDetectionOverlay(..., modifier = Modifier.fillMaxSize())` **before** `ViewfinderRadarOverlay`.

#### [MODIFY] [CameraDashboardCard.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/screens/CameraDashboardCard.kt)
* Declare `IsolatedVisionDetectionOverlay` **before** `ViewfinderRadarOverlay` inside both Landscape and Portrait viewfinders.
* Add a compact `"AI ON" / "AI OFF"` toggle chip in the Camera status/controls header (`enabled = !isRecordingLocked`).

#### [MODIFY] [VisionDashboardCard.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/screens/VisionDashboardCard.kt)
* When `state.isRecordingLocked == true`, display an explicit lock banner (`"AI Vision disabled during active recording"`) and **disable / grey out (`alpha(0.45f)`, `enabled = false`) ALL interactive controls** on `VisionDashboardCard` (master switch, Input Source buttons, Model/Delegate buttons, Confidence slider, Bypass Thermal/Trace switches, and Quick/5m/Suite benchmark buttons).

---

## 5. Verification Plan

### 5.1 Automated Tests (Executed by Agent)
1. **New JVM Unit Tests under `app/src/test/java/com/bajajauto/roadsense/vision/`:**
   * `VisionLifecycleStateMachineTest.kt`: Verifies:
     * Cold launch defaults to `isEnabled = false`, `YOLOV8N_FP16`, `GPU_DELEGATE_V2`, `0.40f`.
     * `AppPreferences` persists `model`, `delegate`, and `confidenceThreshold` (clamped `[0.15f, 0.85f]`) while never persisting `isEnabled`.
     * `onRecordingStateChanged(true)` forces Vision OFF (even from `isEnabled = true`), clears results, sets `isRecordingLocked = true`, and rejects `setEnabled(true)` / `startTop3Suite()` until `onRecordingStateChanged(false)`.
     * Non-recording off-tab `onCameraViewportActiveChanged(false)` soft-pauses (`isSoftPaused = true`) without detaching `isEnabled`, and `true` resumes immediately.
     * `onConfigureFailed` safety fallback drops `visionAnalysisSurface` cleanly.
2. **Run Full JVM Test Suite & Debug Build:**
   ```powershell
   $env:JAVA_HOME = "C:\Users\rakadu1.AHEAD\Android_Studio\android-studio-quail4-windows\android-studio\jbr"
   ./gradlew testDebugUnitTest assembleDebug
   ```

### 5.2 Manual On-Device Verification (`SM-M325F`, Executed by User)
1. **Non-Recording Live Overlay & Z-Order Gate:**
   * Launch app -> verify AI Vision is `OFF` by default (`YOLOv8n FP16` + `GPU v2` @ `0.40f` preselected).
   * Enable `"AI ON"` in `SBS` (with Radar HUD ON) -> verify live `5–10 FPS` bounding boxes draw **behind** Radar lollipops and `"AI"` pill toggles cleanly on `Fullscreen Camera`, `Fullscreen SBS`, and `Camera`.
2. **Strict Recording Exclusion Gate:**
   * While AI Vision is ON (or OFF), tap Record -> verify AI Vision immediately turns OFF before recording starts, all cockpit `"AI"` chips disable (`"AI LOCK"`/`"AI OFF"`), and all controls on the `Vision` card are disabled/greyed out for the entire recording duration.
   * Stop recording -> verify controls re-enable while AI Vision stays OFF (`0` recording interference: `>= 29.5 FPS` MP4, `0` Radar UART drops).
3. **Off-Tab Soft-Pause & Lens Switch Resilience:**
   * Switch `SBS` -> `Radar` -> `SBS` while AI Vision is ON (idle preview): verify soft-pause off-tab and instant GPU-warm resume on return.
