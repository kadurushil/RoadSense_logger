# Phase 2 Implementation Plan — Monocular IPM & Single-Camera Ground Tracker

> **Plan ID:** `126` (implements Phase 2 of [Spec 122](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/122_spec_on_device_vision_ipm_sensor_fusion.md))  
> **Branch:** `Vision`  
> **Depends On:** Phase 1 Complete (`YOLOv8n FP16 GPU v2` @ `10 Hz` nominal, `53–65 ms` latency, `0` errors across 30 min continuous run)  
> **Status:** Approved & In Implementation
> **Brain Artifact Mirror:** `phase2_implementation_plan.md`

---

## 1. Goal Description

Upgrade Phase 1's raw 2D bounding boxes into **metric ground-plane spatial perception (`x_m`, `y_m`, `vx_mps`, `vy_mps`, `range_m`, `ttc_s`, `σ_y`)** using RoadSense's existing 6-DOF extrinsics and Camera2 intrinsics — establishing independent monocular tracking (`VisionTrackManager`) ready for Phase 3 Radar–Camera Track Fusion:

1. **Exact Inverse Perspective Mapping (`VisionIpmProjector`):** Invert [SpatialProjectionEngine.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/fusion/engine/SpatialProjectionEngine.kt) analytically (`R^T`) to project each vehicle detection's bottom-center road contact point `(u_b, v_b)` onto the asphalt ground plane (`Z_world = 0`) in metric Radar/Vehicle coordinates (`x` = lateral `+right`, `y` = longitudinal `+forward`), alongside closed-form quadratic range uncertainty $\sigma_y(y)$.
2. **Zero-GC 2D Ground-Plane Kalman Tracker (`VisionTrackManager`):** Track up to `24` concurrent road vehicles in `[x, y, vx, vy]` metric space + smoothed normalized image bounds using pre-allocated buffers, associating `10 Hz` `YOLOv8n` detections via combined 2D IoU + metric Mahalanobis cost and computing `speed`, `heading` (matching [kinematic_tracker.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/vision/geometry/kinematic_tracker.py)), and `TTC`.
3. **Smooth `30/60 Hz` Canvas Interpolation (`0` Extra Coroutines):** Extrapolate confirmed/coasting boxes and distance tags inside the isolated RenderNode DrawScope between `10 Hz` AI ticks using constant-velocity prediction (`dt = nowMonoNs - snapshot.timestampNs`).
4. **Side-by-Side Range Auditability:** Optionally render monocular IPM targets (`Cyan` diamonds/rings) alongside TI mmWave Radar tracks on the `SBS` BEV Scope (`RadarBevPlot` / `RadarGlBevRenderer`) so monocular range accuracy (`< 12%` at `5–25 m`) can be verified directly against live Radar before Phase 3 fusion.

---

## 2. User Review Required

> [!IMPORTANT]
> **Coordinate Convention & Yaw Parameter Choice:**
> * `CalibrationParameters` carries both `effectiveYawDeg` (`yawDeg + nudgeYawDeg`, default `-1.0°`, representing the calibrated radar-to-camera yaw in `SpatialProjectionEngine`) and `cameraYawDeg` (default `0.0°`, used in PC `CameraExtrinsics`).
> * In Phase 2, projecting with `effectiveYawDeg` makes `VisionIpmProjector` the **exact mathematical inverse** of `SpatialProjectionEngine.project2DRadarToScreen` (`project(ipm(u, v)) == (u, v)` to `< 1e-3 px`), directly yielding coordinates in the **Radar sensor frame (`xRadar +right`, `yRadar +forward`)** for Phase 3 Track Fusion.

> [!NOTE]
> **Strict Phase 1 Guardrails Preserved:**
> * AI Vision remains strictly **OFF & locked** during active recording (`isRecordingLocked = true`).
> * Optional IMU pitch delta stabilization only reads `ImuManager.telemetryState` when **both** live IMU monitoring is already active and `isLiveImuHorizonEnabled` is toggled ON — incurring **0 extra sensor/battery load** otherwise.

---

## 3. Finalized Decisions

1. **BEV Plot IPM Markers (Uncluttered Comparison):** Confirmed & Coasting Vision tracks render as **simple Electric Violet (`#D946EF`) wireframe boxes** (2D rectangle in 2D BEV, 3D wireframe box in 3D BEV) with **no extra BEV text labels**, automatically shown when AI Vision is ON and hidden when OFF.
2. **Track Confirmation Threshold (`TENTATIVE -> CONFIRMED`):** Instant visual feedback on Frame 1 (`TENTATIVE`, `hits = 1..2`) with a thin box + class/`%` only; `#ID`, ground range (`m`), and speed (`km/h`) / `TTC` badges appear once `CONFIRMED` (`hits >= 3` within `500 ms`).
3. **Kalman Process Noise (`q_x`, `q_y`) Derivation:** Both `DEFAULT_PROCESS_NOISE_X = 1.2f` ($\text{m}^2/\text{s}^4$, $\sigma_{a_x} \approx 1.1\text{ m/s}^2$ for lateral cut-ins/lane shifts) and `DEFAULT_PROCESS_NOISE_Y = 2.5f` ($\text{m}^2/\text{s}^4$, $\sigma_{a_y} \approx 1.6\text{ m/s}^2 \approx 0.16g$ RMS for longitudinal braking/acceleration) are tunable continuous white-noise acceleration variances injected via discrete $Q = \sigma_a^2 \begin{bmatrix} \Delta t^4/4 & \Delta t^3/2 \\ \Delta t^3/2 & \Delta t^2 \end{bmatrix}$.

---

## 4. Pipeline Architecture

```mermaid
flowchart LR
    V["10 Hz VisionFrameResult (YOLOv8n FP16)"] -->|"Normalized box bottom (u_n, v_n)"| IPM["VisionIpmProjector (R^T + K^-1)"]
    CAL["CalibrationParameters + CameraIntrinsics"] --> IPM
    IMU["Optional Live IMU ΔPitch (0 load when off)"] --> IPM
    IPM -->|"x_m, y_m, σ_x, σ_y, valid"| TRK["VisionTrackManager (Pre-allocated Kalman Pool)"]
    TRK -->|"Confirmed / Coasting Tracks"| SNAP["VisionFrameResult.tracks"]
    SNAP -->|"Leaf Canvas + dt extrapolation"| OVL["IsolatedVisionDetectionOverlay (#ID, Dist, km/h)"]
    SNAP -->|"Optional Comparison Marker"| BEV["SBS BEV Scope (vs RadarTrack)"]
```

---

## 5. Mathematical Derivation (Parity With `SpatialProjectionEngine` & `ground_plane_projector.py`)

In [SpatialProjectionEngine.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/fusion/engine/SpatialProjectionEngine.kt#L68-L108), forward projection computes:

$$
\begin{bmatrix} x_{\text{cam}} \\ y_{\text{cam}} \\ z_{\text{cam}} \end{bmatrix}
= \mathbf{R}
\begin{bmatrix}
x_{\text{rad}} - \Delta X \\
-(\text{targetHeightM} - \Delta Z) \\
y_{\text{rad}} - \Delta Y
\end{bmatrix},
\qquad
\mathbf{R} = \mathbf{R}_z(\phi)\,\mathbf{R}_x(\theta)\,\mathbf{R}_y(\psi)
$$

where $+Y_{\text{cam}}$ points downward and road elevation relative to the radar plane is $\text{targetHeightM} = -H_{\text{radar}}$, giving constant vertical drop:

$$
H_{\text{cam}} = H_{\text{radar}} + \Delta Z = -( -H_{\text{radar}} - \Delta Z ) > 0
$$

Since $\mathbf{R}$ is orthonormal ($\mathbf{R}^{-1} = \mathbf{R}^T$), unprojecting normalized active-video coordinates $(u_n, v_n) \in [0, 1]^2$ takes normalized intrinsics:

$$
d_{\text{cam}, x} = \frac{u_{\text{px}} - c_x}{f_x}, \qquad d_{\text{cam}, y} = \frac{v_{\text{px}} - c_y}{f_y}, \qquad \mathbf{d}_{\text{cam}} = \begin{bmatrix} d_{\text{cam}, x} \\ d_{\text{cam}, y} \\ 1 \end{bmatrix}
$$

and maps into unrotated mounting coordinates $\mathbf{d}_0 = \mathbf{R}^T \mathbf{d}_{\text{cam}} = [d_{0x}, d_{0y}, d_{0z}]^T$:

* **Horizon & Validity Guard:** Reject rays not pointing downward onto the asphalt ($d_{0y} \le 10^{-4}$), behind/too close ($y_{\text{rad}} < 1.5\text{ m}$), or too shallow/beyond horizon ($y_{\text{rad}} > 75.0\text{ m}$).
* **Closed-Form Intersection:**
  $$k = \frac{H_{\text{cam}}}{d_{0y}} > 0, \qquad x_{\text{rad}} = k \cdot d_{0x} + \Delta X, \qquad y_{\text{rad}} = k \cdot d_{0z} + \Delta Y$$
* **Quadratic Longitudinal & Linear Lateral Uncertainty ($\sigma_u, \sigma_v \approx 4\text{ px}$ at stream res):**
  $$\sigma_y(y) = \max\!\left(0.35,\ \frac{y^2}{f_{y,\text{stream}} \cdot H_{\text{cam}}} \cdot \sigma_v\right), \qquad \sigma_x(y) = \max\!\left(0.25,\ \frac{y}{f_{x,\text{stream}}} \cdot \sigma_u\right)$$
* **Cross-Validation Bridge to `ground_plane_projector.py`:** `x_fwd_m == y_rad` and `y_left_m == -x_rad` when `cameraYawDeg == effectiveYawDeg`.

---

## 6. Proposed Changes

### 6.1 Monocular IPM Geometry Engine (`fusion/engine/`)

#### [NEW] [VisionIpmProjector.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/fusion/engine/VisionIpmProjector.kt)
Create stateless/precomputed IPM projector with zero heap allocation per detection:
```kotlin
data class VisionGroundProjection(
    val xRadarM: Float,      // +Right (matches RadarTrack.x / SpatialProjectionEngine)
    val yRadarM: Float,      // +Forward (matches RadarTrack.y)
    val rangeM: Float,
    val sigmaXM: Float,
    val sigmaYM: Float,
    val isBottomClipped: Boolean
)

class PrecomputedIpmTransform(
    params: CalibrationParameters,
    intrinsics: CameraIntrinsics?,
    imuPitchDeltaDeg: Float = 0f
) {
    fun projectNormalizedBottomCenter(det: VisionDetection): VisionGroundProjection?
    fun projectPixelBottomCenter(uPx: Float, vPx: Float, viewW: Int, viewH: Int): VisionGroundProjection?
}
```
* **Resolution-Independent Normalized Projection:** Uses active video region ratios `(fx / videoWidth, fy / videoHeight, (cx - videoOffsetX) / videoWidth, (cy - videoOffsetY) / videoHeight)` when `intrinsics != null`, falling back cleanly to `CalibrationParameters` `(fx, fy, cx, cy, streamWidth, streamHeight)` during headless `REPLAY_MP4` or unit tests.
* **Bottom-Edge Clipping Flag:** If `det.bottom >= 0.985f` (vehicle bumper/tires extend past bottom of camera image), sets `isBottomClipped = true` and inflates `sigmaYM` (`× 2.0f`) so clipped close-in boxes don't jitter Kalman velocity.

---

### 6.2 Ground-Plane Kalman Tracker (`vision/tracking/`)

#### [NEW] [VisionTrackModels.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/vision/tracking/VisionTrackModels.kt)
Define immutable track outputs + config constants:
* `enum class VisionTrackStatus { TENTATIVE, CONFIRMED, COASTING }`
* `@Immutable data class VisionTrackedObject`:
  * `trackId: Int`, `classId: Int`, `label: String`, `confidence: Float`, `status: VisionTrackStatus`
  * Smoothed normalized box: `left`, `top`, `right`, `bottom`
  * Metric kinematics: `xM`, `yM`, `vxMps`, `vyMps`, `speedMps`, `headingRad: Float?`, `rangeM`, `sigmaXM`, `sigmaYM`, `ttcSec: Float` (`Float.POSITIVE_INFINITY` when opening or $|v_y| < 0.3\text{ m/s}$), `isBottomClipped: Boolean`, `ageFrames: Int`, `missedFrames: Int`
* Helper `VisionTrackedObject.extrapolateAt(dtSec: Float)` used cleanly in DrawScope / BEV (clamped to `dtSec in 0f..0.25f`).

#### [NEW] [VisionTrackManager.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/vision/tracking/VisionTrackManager.kt)
Pre-allocated multi-object ground + image tracker (`MAX_TRACKS = 24`, `MAX_DETS = 32`):
* **Kalman Filter Per Slot (2 decoupled 2×2 filters `[x, vx]` & `[y, vy]`):**
  * Avoids 4×4 matrix inversion in Kotlin (`0` allocations: just 3 scalars `p00, p01, p11` per axis!).
  * Process noise $q_x = 1.2\text{ m}^2/\text{s}^3$, $q_y = 2.5\text{ m}^2/\text{s}^3$; measurement noise $r_x = \sigma_x^2$, $r_y = \sigma_y^2$.
  * Normalized image bbox `[cx, cy, w, h]` smoothed via adaptive $\alpha = 0.55$ on hit + `(dcx/dt, dcy/dt)` velocity for jitter-free overlay rendering.
* **Cost Matrix & Matching Gate:**
  * Match score prefers overlapping 2D boxes (`IoU >= 0.15`) OR nearby ground detections (`d^2_ground <= 9.0` with `|Δx| <= 2.5m`, `|Δy| <= max(4.5m, 0.25 * y)`) within compatible class families (`{car, bus, truck}` or `{motorcycle, bicycle}` or `{person}`).
* **Heading & Moving Gate (Parity With `kinematic_tracker.py`):**
  * Speed `hypot(vx, vy) >= 0.6f` m/s activates circular EMA heading (`alpha = 0.35f`).
* **Lifecycle Timers:**
  * `hits >= 3` within `500 ms` -> `CONFIRMED`
  * Missed gap `<= 400 ms` -> `COASTING` (predicts forward cleanly, confidence decays slowly)
  * Missed gap `> 400 ms` -> slot recycled; `reset()` clears all slots on pipeline stop, recording lock, or off-tab resume after `> 500 ms` gap.

---

### 6.3 Pipeline & ViewModel Wiring (`vision/`, `ui/RadarViewModel.kt`)

#### [MODIFY] [VisionModels.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/vision/VisionModels.kt)
* Extend `VisionFrameResult` with:
  ```kotlin
  val tracks: List<VisionTrackedObject> = emptyList(),
  val trackingMs: Float = 0f,
  val imuPitchDeltaDeg: Float = 0f
  ```
* Extend `VisionUiState` with `val confirmedTrackCount: Int = 0`.

#### [MODIFY] [VisionPipelineController.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/vision/VisionPipelineController.kt)
* Inject lightweight state providers in constructor (with safe defaults for JVM tests):
  ```kotlin
  private val calibrationProvider: () -> CalibrationParameters = { CalibrationParameters() },
  private val intrinsicsProvider: () -> CameraIntrinsics? = { null },
  private val imuPitchProvider: () -> Float? = { null }
  ```
* In `processFrameOnInferThread`:
  1. Construct `PrecomputedIpmTransform(calibrationProvider(), intrinsicsProvider(), imuDelta)`.
  2. Call `val tracks = trackManager.update(out.detections, ipmTransform, scratch.timestampNs)` (`< 0.3 ms`).
  3. Populate `tracks`, `trackingMs`, and `imuPitchDeltaDeg` on `VisionFrameResult`.
  4. Include `trk=%d` in the 10-second `VisionHealth` telemetry line.
* Call `trackManager.reset()` in `stopPipeline()` and whenever soft-paused -> resumed across `> 500 ms` gaps so ghost tracks never carry across tab switches.

#### [MODIFY] [RadarViewModel.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/RadarViewModel.kt)
* Wire providers into `VisionPipelineController`:
  * `calibrationProvider = { _calibrationParams.value }`
  * `intrinsicsProvider = { _activeIntrinsics.value }`
  * `imuPitchProvider = { if (_isLiveImuHorizonEnabled.value && imuManager.telemetryState.value.isMonitoring) imuManager.telemetryState.value.pitchDeg - _calibrationParams.value.pitchDeg else null }`
* Optionally add `bevShowVisionTracks` toggle (`DebugToggles` + `AppPreferences`, pending Open Question #1).

---

### 6.4 Smooth Overlay & Optional BEV Visualization (`ui/components/`)

#### [MODIFY] [VisionDetectionOverlay.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/VisionDetectionOverlay.kt)
* Prefer `res.tracks` when non-empty (falling back cleanly to `res.detections` for unit/legacy callers):
  * `CONFIRMED`: Solid `2.2dp` class-colored box, small bottom-center contact dot `(u_b, v_b)`, top badge `#ID CAR 14.2m` (plus speed `38km/h` when moving or `TTC 2.1s` amber highlight when closing within `< 3.0s`). If `sigmaYM > 3.0m` or `isBottomClipped`, prefix range with `~` (e.g. `~34m`) to convey range uncertainty.
  * `COASTING`: Translucent dashed/dimmed box so occlusion gaps don't flash.
  * `TENTATIVE`: Thin `1.4dp` box with class + `%` only (zero visual clutter from 1-frame noise).
* **Interpolated Prediction Loop:** When `isVisionEnabled && res.tracks.any { it.status != TENTATIVE }`, attach a lightweight `LaunchedEffect(res.frameTimestampNs)` frame-clock ticker updating a `drawFrameMonoNs` `MutableLongState` (read **only inside `Canvas` DrawScope**!) so boxes and metric range labels interpolate smoothly at 30 Hz between 10 Hz YOLO inferences with `0` parent recompositions.

#### [MODIFY] [RadarBevPlot.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/RadarBevPlot.kt) *(Conditional on Open Question #1)*
* If Vision is active and `bevShowVisionTracks` is enabled, read `viewModel.latestVisionResult` inside the existing BEV plot and render `CONFIRMED` monocular IPM positions as hollow cyan diamonds with `#ID 14.2m` labels (clearly distinguishable from solid yellow/red Radar tracks) for live visual accuracy comparison.

---

## 7. Verification Plan

### 7.1 Automated Tests (Executed by Agent)
1. **[NEW] `VisionIpmProjectorTest.kt` (`app/src/test/.../fusion/engine/`):**
   * **Exact Round-Trip Test:** Project synthetic ground points `(xRadar, yRadar)` across `5m..50m` and `-10m..+10m` with non-zero pitch (`7°`), yaw (`-1.5°`), roll (`2°`), and mounting offsets via `SpatialProjectionEngine.project2DRadarToScreen`, feed normalized bottom-centers into `VisionIpmProjector`, verify `|Δx| < 0.01m` and `|Δy| < 0.01m`.
   * **PC Parity Test:** Verify `yRadarM == x_fwd_m` and `-xRadarM == y_left_m` against reference outputs from `tools/vision/geometry/ground_plane_projector.py`.
   * **Horizon / Bounds Rejection:** Confirm detections above horizon, `< 1.5m`, or `> 75m` safely return `null`; confirm clipped boxes (`bottom = 0.99f`) inflate `sigmaYM`.
   * **Uncertainty Scaling:** Confirm $\sigma_y(30\text{m}) / \sigma_y(10\text{m}) \approx 9\times$ (quadratic growth).
2. **[NEW] `VisionTrackManagerTest.kt` (`app/src/test/.../vision/tracking/`):**
   * Verify `TENTATIVE` (`1..2` hits) promotes to `CONFIRMED` on hit `3` within `500 ms`.
   * Verify constant-velocity approach (`y: 25m -> 15m` over `1.0s` = `-10 m/s` closing speed) converges `vyMps` within `±15%` and computes expected TTC.
   * Verify occlusion coasting (`<= 400 ms`) retains ID and extrapolates position, then deletes cleanly at `> 400 ms`.
   * Verify `reset()` clears all tracks and ID counters cleanly.
3. **Run Full JVM Test Suite & Debug Build:**
   ```powershell
   $env:JAVA_HOME = "C:\Users\rakadu1.AHEAD\Android_Studio\android-studio-quail4-windows\android-studio\jbr"
   ./gradlew testDebugUnitTest assembleDebug
   ```

### 7.2 Manual On-Device Verification (`SM-M325F`, Executed by User)
1. **Static Distance Benchmark (`5–25 m`):**
   * Point phone (mounted / calibrated in `SBS` with `YOLOv8n FP16 GPU v2` ON) at a parked car/motorcycle at known markers `5 m, 10 m, 15 m, 20 m, 25 m` (or alongside Radar stationary distance readout).
   * Verify monocular IPM readout is within **`< 12%`** of Radar / true distance across `5–25 m`.
2. **Smooth Tracking & SBS BEV Comparison:**
   * Observe approaching/receding traffic on `SBS` (with Radar connected, no recording): verify `#ID`, `m` range, and `km/h` speed track smoothly between `10 Hz` AI ticks and align cleanly with Radar tracks on both Camera HUD and BEV Plot.
3. **Zero-Interference & Lockout Verification:**
   * Verify `0` crashes/errors, `< 1 ms` tracking overhead per frame in `VisionHealth` logs, and automatic reset/lockout when recording starts or AI Vision turns OFF.
