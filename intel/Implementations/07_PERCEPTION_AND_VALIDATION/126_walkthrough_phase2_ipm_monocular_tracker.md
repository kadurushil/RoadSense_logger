# Phase 2 Walkthrough — Monocular IPM & Single-Camera Ground Tracker

> **Plan Implemented:** [126_plan_phase2_ipm_monocular_tracker.md](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/126_plan_phase2_ipm_monocular_tracker.md)  
> **Specification:** [122_spec_on_device_vision_ipm_sensor_fusion.md](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/122_spec_on_device_vision_ipm_sensor_fusion.md)  
> **Branch:** `Vision`  
> **Brain Artifact Mirror:** `walkthrough.md`

---

## 1. Architecture & Data Flow

Phase 2 upgrades Phase 1's `10 Hz` `YOLOv8n FP16 (GPU v2)` 2D detections into real-time **metric ground coordinates `(x_m, y_m, vx_mps, vy_mps, range_m, ttc_s, σ_x, σ_y)`** in RoadSense's radar/vehicle coordinate frame without adding background threads or interfering with recording guardrails:

```mermaid
flowchart LR
    DET["10 Hz VisionDetector (YOLOv8n FP16)"] -->|"Normalized box bottom-center"| IPM["PrecomputedIpmTransform (R^T + K^-1)"]
    CAL["CalibrationParameters + CameraIntrinsics"] --> IPM
    IMU["Optional Live IMU ΔPitch (0 load when off)"] --> IPM
    IPM -->|"xRadarM, yRadarM, σ_x, σ_y"| TRK["VisionTrackManager (24-Slot Kalman Pool)"]
    TRK -->|"TENTATIVE / CONFIRMED / COASTING"| RES["VisionFrameResult.tracks"]
    RES -->|"Choreographer dt interpolation"| HUD["IsolatedVisionDetectionOverlay"]
    RES -->|"LIVE_CAMERA active only"| BEV["GL 2D/3D & Skia BEV (#D946EF Wireframes)"]
```

---

## 2. Changes Made

### 2.1 Inverse Perspective Mapping Geometry (`fusion/engine/`)
* **[NEW] [VisionIpmProjector.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/fusion/engine/VisionIpmProjector.kt):**
  * Implements `PrecomputedIpmTransform`, the exact analytical inverse ($R^T$ with $\mathbf{R} = \mathbf{R}_z(\phi)\mathbf{R}_x(\theta)\mathbf{R}_y(\psi)$) of [SpatialProjectionEngine.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/fusion/engine/SpatialProjectionEngine.kt), matching `tools/vision/geometry/ground_plane_projector.py`.
  * Uses resolution-independent normalized intrinsics over active video bounds `(fx / videoWidth, fy / videoHeight, ...)` with fallback to `CalibrationParameters` for headless replay and unit tests.
  * Guards rays near/above the horizon (`d0y <= 1e-4f`) and clamps longitudinal ground intersections to `[1.5 m, 75.0 m]`.
  * Propagates quadratic longitudinal uncertainty $\sigma_y(y) = \max(0.35, \frac{y^2}{f_y H_{\text{cam}}} \sigma_v)$ and lateral uncertainty $\sigma_x(y) = \max(0.25, \frac{y}{f_x} \sigma_u)$, inflating $\sigma_y$ by $2\times$ when a box's bottom edge is clipped at the bottom of the frame (`bottom >= 0.985f`).

### 2.2 Zero-GC Ground-Plane Kalman Tracker (`vision/tracking/`)
* **[NEW] [VisionTrackModels.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/vision/tracking/VisionTrackModels.kt):**
  * Defines `VisionTrackStatus` (`TENTATIVE`, `CONFIRMED`, `COASTING`) and immutable `VisionTrackedObject` snapshots with zero-allocation `extrapolatedBox(dtSec, outRect4)` and `extrapolatedRangeM(dtSec)` helpers (`dt` clamped to `[0, 0.25] s`).
* **[NEW] [VisionTrackManager.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/vision/tracking/VisionTrackManager.kt):**
  * Pre-allocates `24` reusable track slots and cost/match arrays (no per-frame `Array`/`Matrix` churn).
  * Runs two decoupled 2×2 scalar constant-velocity Kalman filters (`[x, vx]` and `[y, vy]`) driven by IPM measurement variances `(σ_x², σ_y²)` and tunable continuous white-noise acceleration process variances:
    * `DEFAULT_PROCESS_NOISE_X = 1.2f` ($\text{m}^2/\text{s}^4$, $\sigma_{a_x} \approx 1.1\text{ m/s}^2$ for cut-ins/lane shifts)
    * `DEFAULT_PROCESS_NOISE_Y = 2.5f` ($\text{m}^2/\text{s}^4$, $\sigma_{a_y} \approx 1.6\text{ m/s}^2 \approx 0.16g$ RMS for braking/acceleration)
  * Associates detections using class-family compatibility (`{car, truck, bus}`, `{motorcycle, bicycle}`, `{person}`), 2D IoU (`>= 0.15`), and Mahalanobis ground distance (`d² <= 9.0`).
  * Promotes `TENTATIVE -> CONFIRMED` after `3` hits within `500 ms`, coasts missed confirmed tracks up to `400 ms`, prunes stale tracks cleanly, and computes smoothed heading (`speed >= 0.6 m/s`) and `TTC`.

### 2.3 Pipeline & ViewModel Integration
* **[MODIFY] [VisionModels.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/vision/VisionModels.kt):** Added `tracks`, `trackingMs`, and `imuPitchDeltaDeg` to `VisionFrameResult`, plus `confirmedTrackCount` to `VisionUiState`.
* **[MODIFY] [VisionPipelineController.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/vision/VisionPipelineController.kt):** Runs IPM + `VisionTrackManager.update(...)` on `Vision-Infer`, emits `trk` and `trkMs` in `VisionTrace` and 10s `VisionHealth` logs, and calls `trackManager.reset()` on stop or soft-pause.
* **[MODIFY] [RadarViewModel.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/RadarViewModel.kt):** Wires live `_calibrationParams`, `_activeIntrinsics`, and optional IMU pitch delta (active only when `_isLiveImuHorizonEnabled` and `imuManager.telemetryState.value.isMonitoring` are both `true`).

### 2.4 Overlay Interpolation & BEV Comparison Wireframes (`ui/components/`)
* **[MODIFY] [VisionDetectionOverlay.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/VisionDetectionOverlay.kt):**
  * Drives smooth frame-clock box & distance interpolation inside `Canvas` DrawScope via `withFrameNanos` whenever confirmed/coasting tracks are present (zero parent recompositions).
  * Renders `TENTATIVE` detections immediately as thin boxes (`CLASS %`), `CONFIRMED` tracks with solid boxes, bottom-center road contact dots, `#ID CLASS 14.2m` + `km/h` / `TTC` badges (`~` prefix when `sigmaYM > 3.0 m` or clipped), and `COASTING` tracks with dashed translucent strokes.
* **[MODIFY] [BevGlVertexPacker.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/gl/BevGlVertexPacker.kt), [RadarGlBevRenderer.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/gl/RadarGlBevRenderer.kt), [RadarGlBevView.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/gl/RadarGlBevView.kt) & [RadarBevPlot.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/RadarBevPlot.kt):**
  * Renders confirmed & coasting `LIVE_CAMERA` Vision tracks as simple Electric Violet (`#D946EF`) wireframe rectangles (2D BEV) and 3D wireframe boxes (3D Orbit GL) with zero extra BEV text labels, remaining completely idle when AI Vision is OFF, soft-paused, or recording-locked.

---

## 3. Verification Results

### 3.1 Automated JVM Unit Tests & Debug APK Build
* **[NEW] [VisionIpmProjectorTest.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/fusion/engine/VisionIpmProjectorTest.kt):**
  * Round-trip parity against `SpatialProjectionEngine.project2DRadarToScreen` across `(-4.5..5.0 m, 5.0..48.0 m)` with pitch `7.0°`, yaw `-1.5°`, roll `2.0°` (`|Δx| < 0.02 m`, `|Δy| < 0.02 m`).
  * Analytical parity with Python `ground_plane_projector.py` reference (`u=960, v=800 -> ~4.77 m`).
  * Horizon (`vNorm = 0.15f`) and out-of-range (`> 75 m` / `< 1.5 m`) rejection, plus quadratic $\sigma_y$ scaling and bottom-clipping inflation.
* **[NEW] [VisionTrackManagerTest.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/vision/tracking/VisionTrackManagerTest.kt):**
  * `TENTATIVE` (hits 1–2) -> `CONFIRMED` (hit 3 within `500 ms`), `-10 m/s` constant-velocity convergence & TTC calculation, `400 ms` coast/prune lifecycle, class-family gating, and `reset()`.
* **Command Run (after final edit):**
  ```powershell
  $env:JAVA_HOME = "C:\Users\rakadu1.AHEAD\Android_Studio\android-studio-quail4-windows\android-studio\jbr"
  ./gradlew testDebugUnitTest assembleDebug
  ```
  * **Outcome:** `BUILD SUCCESSFUL in 22s` (all `211` unit tests passed; [app-debug.apk](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/build/outputs/apk/debug/app-debug.apk) built cleanly).

### 3.2 Manual On-Device Validation Checklist (`SM-M325F`)
1. **Static Distance Accuracy (`5–25 m`):** With calibration verified and `AI ON` in `SBS`, check reported `#ID CAR X.Xm` against physical `5 / 10 / 15 / 20 / 25 m` markers or TI Radar targets (`< 12%` target error).
2. **Smooth Tracking & Overlay Clarity:** Verify raw `TENTATIVE` boxes appear immediately on detection, `#ID` + `m` + `km/h` populate once `CONFIRMED`, and boxes glide smoothly between 10 Hz updates without obscuring Radar lollipops.
3. **Uncluttered BEV Comparison & Lockout:** Verify Electric Violet (`#D946EF`) wireframe boxes appear in 2D/3D BEV alongside TI Radar targets when AI Vision is ON and vanish cleanly on Vision OFF or recording start.
