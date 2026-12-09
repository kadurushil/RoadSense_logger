# Plan 127 — Handheld Dynamic Extrinsics, Live IMU Attitude & Online Camera Height Estimation

> **Plan ID:** `127` (extends Phase 2 [Plan 126](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/126_plan_phase2_ipm_monocular_tracker.md) & [Spec 122](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/122_spec_on_device_vision_ipm_sensor_fusion.md))  
> **Branch:** `Vision`  
> **Target Device:** Samsung Galaxy M32 (`SM-M325F`, LSM6DSL IMU, Mali-G52 MC2, `10 Hz` `YOLOv8n FP16 GPU v2`)  
> **Status:** Approved & In Implementation  
> **Brain Artifact Mirror:** `handheld_dynamic_ipm_plan.md`

---

## 1. Goal Description & Root Cause

In rigid vehicle mounts (`MOUNTED_CALIBRATED`), static pitch $\theta$, roll $\phi$, and elevation $H_{\text{cam}}$ stay fixed, so monocular Inverse Perspective Mapping (IPM) is accurate to `< 12%` across `5–25 m`. When **held in hand**, however, two physical effects destabilize longitudinal distance:

1. **Quadratic Pitch Sensitivity:** Because $Z \approx \frac{H_{\text{cam}}}{\tan(\theta + \alpha_v)}$, differentiating with respect to pitch $\theta$ yields:
   $$\left|\frac{\partial Z}{\partial \theta}\right| \approx \frac{Z^2}{H_{\text{cam}}}$$
   At $Z = 15\text{ m}$ and $H_{\text{cam}} = 1.4\text{ m}$, a casual **`3°` (`0.052 rad`) hand tilt** shifts reported distance by **`~8.4 m` (`> 50%` error)** — and tilting slightly above level pushes objects across the horizon (`null`).
2. **Unobservable Handheld Height ($H_{\text{cam}}$):** An IMU measures gravity direction (giving drift-free **pitch** and **roll**) but cannot directly observe absolute height above the floor (double-integrating vertical acceleration drifts meters within seconds).

This plan evaluates how robotics and mobile AR solve this problem in production, and specifies a lightweight, zero-ML-overhead **Handheld Dynamic Mode** for RoadSense.

---

## 2. Industry-Standard Robotics Approaches (Trade-Off Comparison for `SM-M325F`)

| Industry Approach | How Robotics / AR Uses It | Accuracy | Cost on `SM-M325F` | Verdict for RoadSense |
| :--- | :--- | :---: | :---: | :--- |
| **1. IMU Attitude + Horizon-Ratio $H_{\text{cam}}$ + Semantic Size-Prior IVW Fusion** *(Criminisi / Hoiem / Automotive Monocular)* | 6-axis IMU (`GAME_ROTATION_VECTOR`) locks live gravity-referenced pitch $\theta(t)$ & roll $\phi(t)$ (exact horizon). Ground-anchored objects (`person`, `car`) solve $H_{\text{cam}}$ via the **Horizon-Ratio cross-ratio**, and **Inverse-Variance Weighting (IVW)** fuses IPM with pinhole height-prior depth $Z_{\text{size}}$. | **`±10–15%`** (steady hand or walking) | **`< 0.3 ms` CPU**, `0` extra neural models, `< 1%` battery | **✅ RECOMMENDED (Best fit for RoadSense)** — Zero Camera2 conflicts, works indoors, outdoors, handheld, and inside vehicles. |
| **2. Visual-Inertial Odometry (VIO) + RANSAC Ground Plane** *(Google ARCore, Apple ARKit, OpenVINS / VINS-Mono)* | Tightly couples optical feature tracking + `9.81 m/s²` IMU scale to build a 3D sparse point cloud and fit a RANSAC horizontal ground plane (`H_cam` directly measured to `±3 cm` with zero class-size assumptions). | **`±3–5%`** (walking / slow pan) | Heavy (`35–50%` CPU+GPU), **exclusive Camera2 ownership** | **❌ NOT RECOMMENDED as primary** — `ArSession` hijacks Camera2 (breaks RoadSense's `AutoFitSurfaceView`, `MediaRecorder`, `VisionFrameTap`) AND **fails inside moving vehicles** (VIO assumes a static world). |
| **3. Monocular Metric Depth Networks** *(Depth Anything V2, ZoeDepth, UniDepth)* | Runs a second neural network predicting dense per-pixel depth in meters (no flat-ground or camera-height assumptions). | **`±8–15%`** | **`150–350 ms`** on Mali-G52 + ViT `BATCH_MATMUL`/`SOFTMAX` OpenCL bugs | **❌ IMPRACTICAL ON-DEVICE** — Would collapse live preview to `2–3 FPS` and spike thermals. Already reserved for PC CUDA offline tooling (`tools/vision/video_depth_anything/`). |
| **4. Radar-Anchored Online Extrinsics Calibration** *(Automotive Sensor Fusion)* | Cross-checks camera tracks against TI mmWave Radar tracks to solve live $\Delta\theta$ and $H_{\text{cam}}$ automatically when mounted. | **`±2–5%`** | `< 0.1 ms` | **✅ PHASE 3 COMPLEMENT** — Ideal for mounted automotive drives once Radar–Camera fusion is live, but unavailable when holding the phone standalone without Radar. |

---

## 3. Recommended Solution Architecture (Approach #1)

Your intuition — **real-time IMU attitude + inferring camera height from ground-anchored humans/cars** — is in fact a well-established projective-geometry theorem (**Criminisi / Hoiem Single-View Metrology**). Here is the exact, numerically stable formulation:

### 3.1 Live IMU Gravity-Referenced Pitch $\theta(t)$ & Roll $\phi(t)$
* **Sensor:** Android hardware-fused `Sensor.TYPE_GAME_ROTATION_VECTOR` (6-axis gyro + accelerometer AHRS — immune to magnetic distortion inside cars/buildings, zero drift in gravity-referenced pitch & roll).
* **Sampling Strategy (Low Overhead):**
  * Register an attitude-only listener on `ImuManager` at `SENSOR_DELAY_UI` (`~15–20 Hz`, `50–66 ms` period) ONLY when `AI Vision` is ON **and** `HANDHELD_DYNAMIC` mode is active.
  * Store `(livePitchDeg, liveRollDeg, attitudeTimestampNs)` in `@Volatile` primitive fields — **0 Compose StateFlow emissions, 0 allocations**.
  * Each `10 Hz` Vision inference frame simply reads the latest `(livePitchDeg, liveRollDeg)` lock-free (`0 ms` latency, naturally matched to the `10 Hz` camera cadence!).
  * **Orientation Sign & Display Rotation:** Reuse `ImuManager.kt`'s already-verified `asin(R[8])` camera pitch and rotation-aware lateral roll (`ROTATION_0 / 90 / 180 / 270`). When handheld, set yaw relative to camera boresight to `0°` and offsets `setbackM = 0`, `lateralOffsetM = 0`.
  * **Short-Window Gyro Smoothing:** Apply a light low-pass filter (`alpha = 0.45` at `10 Hz`) to reject high-frequency hand tremor without adding noticeable lag during intentional tilts.

### 3.2 Solving Unknown Camera Height ($H_{\text{cam}}$) via the Horizon-Ratio Cross-Ratio
Once live IMU pitch $\theta(t)$ and roll $\phi(t)$ are known, we know the exact **horizon line** $v_{\text{horizon}}(u)$ across the image. Now consider any unclipped ground-standing object (`person`, `car`, `motorcycle`, `bus`, `truck`) with known real-world height prior $H_{\text{prior}}$:

1. **Roll-Rectify Box Top & Bottom Rays:** Rotate normalized box top-center and bottom-center rays by $-\phi(t)$ around the optical axis so vertical coordinates align with gravity, giving rectified image height $h'_{\text{px}}$ and bottom-to-horizon distance $\Delta v_{\text{bot}} = v'_{\text{bot}} - v'_{\text{horizon}}$.
2. **Closed-Form Horizon-Ratio Height Observation (Focal-Length & Distance Invariant!):**
   By similar triangles on the vertical plane perpendicular to the ground:
   $$\boxed{H_{\text{cam, obs}} = H_{\text{prior}} \cdot \frac{v'_{\text{bot}} - v'_{\text{horizon}}}{v'_{\text{bot}} - v'_{\text{top}}}}$$
   *Example:* If the IMU horizon line cuts a standing `person` ($H_{\text{prior}} = 1.70\text{ m}$) at `75%` of their height up from their feet, then regardless of whether the person is `4 m` away or `18 m` away, the phone is physically at $0.75 \times 1.70 = \mathbf{1.275\text{ m}}$ above the floor!
3. **Strict Gating & Robust 1D Huber/Kalman Height Estimator (`OnlineCameraHeightEstimator`):**
   * Only accept height observations from **CONFIRMED**, **unclipped** objects (`top > 0.04`, `bottom < 0.96`), high confidence (`>= 0.55`), vertical span `>= 0.08` of image height, and `v'_bot > v'_horizon + 0.03` (well below horizon).
   * Class height priors & relative uncertainty ($\text{CV} = \sigma_H / H$):
     * `person`: $H = 1.70\text{ m}$, $\text{CV} = 0.09$ *(highest trust — adult human height varies least!)*
     * `car`: $H = 1.50\text{ m}$, $\text{CV} = 0.12$ *(sedan/hatchback/compact SUV average)*
     * `motorcycle`: $H = 1.25\text{ m}$, $\text{CV} = 0.14$
     * `bicycle`: $H = 1.55\text{ m}$ *(with rider)*, $\text{CV} = 0.15$
     * `bus` / `truck`: $H = 3.00\text{ m}$, $\text{CV} = 0.22$ *(low weight due to wide variety)*
   * Initialize `hCamEst = 1.35 m` (typical standing chest/shoulder handheld height) with initial variance `P_h = 0.25 m²` (`σ_H = 0.50 m`).
   * Update `hCamEst` with a **Huber-clamped 1D Kalman update** (clamping single-frame innovation to `±0.25 m` and adding tiny process noise `q_H = 0.002 m²/s` so if the user crouches down from `1.5 m` to `0.8 m`, `hCamEst` smoothly adapts over `~3–5 s` while ignoring outliers like a seated person or tall van!).
   * Clamp final `hCamEst` to `[0.45 m, 2.40 m]`.

### 3.3 Inverse-Variance Weighted (IVW) Depth Fusion ($Z_{\text{IPM}} + Z_{\text{size}}$)
Even with live IMU pitch/roll and converged $\hat{H}_{\text{cam}}$, two failure modes remain if using IPM alone:
* **Holding the phone level/upward** ($\theta \approx 0^\circ$ or $< 0^\circ$): $v'_{\text{bot}} \approx v'_{\text{horizon}}$, causing $\sigma_{\text{IPM}} \to \infty$ (horizon blow-up).
* **Sitting on stairs / sloped floor / ramp**: flat-ground assumption temporarily breaks.

Meanwhile, **Semantic Height-Prior Pinhole Depth** is completely independent of camera height and floor slope:
$$Z_{\text{size}} = \frac{f_y \cdot H_{\text{prior}}}{h'_{\text{px}}} \cdot \cos(\theta_{\text{eff}}), \qquad \sigma_{Z,\text{size}} = Z_{\text{size}} \cdot \text{CV}_{\text{class}}$$
*(Rejected if `top <= 0.02` or `bottom >= 0.98`, i.e., vertically clipped!)*

By fusing **both** measurements via **Inverse-Variance Weighting (IVW)** inside `VisionIpmProjector` when in `HANDHELD_DYNAMIC` mode:

$$\sigma_{\text{IPM}}^2 = \left(\frac{Z_{\text{IPM}}^2}{f_y \hat{H}_{\text{cam}}} \sigma_v\right)^2 + \left(\frac{Z_{\text{IPM}}^2}{\hat{H}_{\text{cam}}} \sigma_{\theta}\right)^2 + \left(\frac{Z_{\text{IPM}}}{\hat{H}_{\text{cam}}} \sigma_{H}\right)^2$$

$$Z_{\text{fused}} = \frac{Z_{\text{IPM}} / \sigma_{\text{IPM}}^2 + Z_{\text{size}} / \sigma_{Z,\text{size}}^2}{1 / \sigma_{\text{IPM}}^2 + 1 / \sigma_{Z,\text{size}}^2}, \qquad \sigma_{Z,\text{fused}} = \left(\frac{1}{\sigma_{\text{IPM}}^2} + \frac{1}{\sigma_{Z,\text{size}}^2}\right)^{-1/2}$$

**Why this is rock-solid in every handheld scenario:**
1. **Phone tilted down nicely at a car (`θ = 8°`, `H_cam` converged):** Both IPM and size-prior agree; IVW weights IPM heavily at short/medium range (`5–15 m`) and smoothly blends size-prior at far range (`> 20 m`) where IPM's $Z^2$ error grows!
2. **User raises phone level (`θ ≈ 0°`, horizon blow-up):** $\sigma_{\text{IPM}} \to \infty$ (or IPM returns `null`), so IVW seamlessly shifts `100%` weight to $Z_{\text{size}}$ — distance **never disappears or spikes to 75 m**!
3. **User points phone downward so top of a close car is cut off (`top < 0.02`):** $Z_{\text{size}}$ is gated off, and IVW seamlessly relies `100%` on IMU-stabilized $Z_{\text{IPM}}$!
4. **Mounted Vehicle Mode (`MOUNTED_CALIBRATED`):** Keeps pure calibrated Phase 2 geometry (`0` semantic-prior bias, exact radar-frame parity for Phase 3 Fusion).

---

## 4. Pipeline Diagram

```mermaid
flowchart LR
    IMU["ImuManager (Attitude-Only GAME_ROTATION_VECTOR)"] -->|"Volatile θ(t), φ(t)"| MODE{"VisionExtrinsicsMode"}
    CAL["CalibrationParameters (Mounted Rigid)"] --> MODE
    MODE -->|"MOUNTED"| IPM["PrecomputedIpmTransform (Rigid Radar Frame)"]
    MODE -->|"HANDHELD"| DYN["Dynamic Handheld Estimator"]
    DYN -->|"Horizon-Ratio from unclipped boxes"| HEST["OnlineCameraHeightEstimator (1D Huber KF -> Ĥ_cam, σ_H)"]
    HEST --> IVW["IVW Fusion (Z_IPM + Z_size)"]
    DYN -->|"Live θ(t), φ(t)"| IVW
    IPM --> TRK["VisionTrackManager (Kalman Tracker)"]
    IVW --> TRK
```

---

## 5. User Review Required & Open Questions

> [!IMPORTANT]
> **Two Distinct Modes Keep Automotive Precision Untouched:**
> * **`MOUNTED` (Default):** Uses your calibrated `radar_camera_calib.json` extrinsics (`pitchDeg`, `rollDeg`, `yawDeg`, `radarHeightM + heightOffsetM`) for exact Radar–Camera spatial parity (Phase 3).
> * **`HANDHELD`:** Activates low-overhead `TYPE_GAME_ROTATION_VECTOR` attitude tracking (`θ(t)`, `φ(t)`), Horizon-Ratio online `Ĥ_cam` estimation, and IVW (`IPM + Size Prior`) depth fusion.

### Finalized Decisions
1. **Mode Switch Placement:** `Mounted` / `Handheld` selector lives on `VisionDashboardCard` (persisted in `AppPreferences`) with a compact `| HH H=1.38m` indicator inside the Vision HUD pill so `SBS` stays uncluttered.
2. **Height Strategy in Handheld Mode:** Defaults to `Auto (Horizon-Ratio)` starting from `1.35 m`, paired with quick presets (`Auto`, `1.1m`, `1.35m`, `1.6m`).

---

## 6. Proposed Code Changes (Upon Approval)

### 6.1 Lightweight Attitude-Only IMU Subscription (`imu/ImuManager.kt`)
#### [MODIFY] [ImuManager.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/imu/ImuManager.kt)
* Add lightweight ref-counted `startVisionAttitudeTracking()` / `stopVisionAttitudeTracking()` registering **only** `Sensor.TYPE_GAME_ROTATION_VECTOR` at `SensorManager.SENSOR_DELAY_UI` (`~15–20 Hz`) on `backgroundHandler` (zero `StateFlow` emission, zero `clone()` allocations) writing `@Volatile var liveVisionPitchDeg`, `@Volatile var liveVisionRollDeg`, `@Volatile var hasValidVisionAttitude`.
* Reuse the existing `liveTelemetryListener` orientation math if full `104 Hz` IMU monitoring is already active so we never double-register the sensor.
* Automatically pause/release whenever Vision stops or recording locks Vision OFF.

---

### 6.2 Online Height & Semantic Size-Prior Depth Fusion (`fusion/engine/`)
#### [NEW] [OnlineCameraHeightEstimator.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/fusion/engine/OnlineCameraHeightEstimator.kt)
* Implements Horizon-Ratio cross-ratio observation (`H_obs = H_prior * (v'_bot - v'_horizon) / (v'_bot - v'_top)`) + 1D Huber-clamped recursive estimator (`hCamEstM`, `sigmaHM`, `observationCount`, `reset(initialHeightM)`).
* Includes `VisionHeightPriorTable` (`person=1.70m`, `car=1.50m`, `motorcycle=1.25m`, `bicycle=1.55m`, `bus=3.00m`, `truck=3.00m` with class CVs).

#### [NEW] [SemanticDepthEstimator.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/fusion/engine/SemanticDepthEstimator.kt)
* Computes roll-rectified height-prior depth $Z_{\text{size}}$ + lateral $X_{\text{size}} = Z_{\text{size}} \cdot (u_c - c_x)/f_x$ + $\sigma_{Z,\text{size}}$ for unclipped detections, plus `fuseIpmAndSemantic(...)` Inverse-Variance Weighting (IVW) helper returning a standard `VisionGroundProjection`.

#### [MODIFY] [VisionIpmProjector.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/fusion/engine/VisionIpmProjector.kt)
* Support optional `overridePitchDeg: Float?`, `overrideRollDeg: Float?`, `overrideHeightM: Float?`, `overrideYawDeg: Float?`, `zeroOffsets: Boolean = false`, plus `angularPitchSigmaRad: Float` and `heightSigmaM: Float` in `PrecomputedIpmTransform` so handheld angular jitter & height uncertainty propagate naturally into `sigmaYM` (and downstream Kalman weighting!).
* Expose `horizonNormY(uNorm: Float): Float` for Horizon-Ratio height updates.

---

### 6.3 Pipeline, Preferences & UI Controls (`vision/`, `storage/`, `ui/`)
#### [MODIFY] [VisionModels.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/vision/VisionModels.kt) & [AppPreferences.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/storage/AppPreferences.kt)
* Add `enum class VisionExtrinsicsMode { MOUNTED_CALIBRATED, HANDHELD_DYNAMIC }` and `enum class HandheldHeightPreset(val label: String, val heightM: Float?) { AUTO("Auto", null), SEATED("1.1m", 1.10f), CHEST("1.35m", 1.35f), EYE("1.6m", 1.60f) }`.
* Persist both in `AppPreferences` (default `MOUNTED_CALIBRATED` and `AUTO`).
* Expose live `estimatedHeightM`, `livePitchDeg`, `liveRollDeg`, and `extrinsicsMode` in `VisionUiState` / `VisionFrameResult`.

#### [MODIFY] [VisionPipelineController.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/vision/VisionPipelineController.kt) & [RadarViewModel.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/RadarViewModel.kt)
* Start/stop `imuManager.startVisionAttitudeTracking()` automatically when `isEnabled && extrinsicsMode == HANDHELD_DYNAMIC` (always stopped on disable, recording lock, or off-tab pause).
* In `HANDHELD_DYNAMIC` mode: smooth `(livePitchDeg, liveRollDeg)`, run `OnlineCameraHeightEstimator.update(...)` on confirmed unclipped tracks (when preset is `AUTO`), and fuse `PrecomputedIpmTransform` + `SemanticDepthEstimator` via IVW before feeding `VisionTrackManager`.

#### [MODIFY] [VisionDashboardCard.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/screens/VisionDashboardCard.kt) & [VisionDetectionOverlay.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/VisionDetectionOverlay.kt)
* Add compact **`EXTRINSICS MODE`** selector (`Mounted` / `Handheld`) + Handheld Height row (`Auto` / `1.1m` / `1.35m` / `1.6m`) inside `VisionDashboardCard` (disabled/greyed out while recording, matching Phase 1 lock rules).
* In `VisionDetectionOverlay`, append `| HH H=1.38m` to the HUD pill when `HANDHELD_DYNAMIC` is active so live height convergence is immediately visible.

---

## 7. Verification Plan

### 7.1 Automated JVM Unit Tests
1. **[NEW] `OnlineCameraHeightEstimatorTest.kt`:**
   * Synthetic standing person (`1.70 m`) at `5 m, 10 m, 15 m` viewed from true camera heights `0.90 m, 1.35 m, 1.75 m` with pitches `+3°..+15°` and roll `±10°`: verify estimator converges within **`±8 cm`** within `15` frames (`1.5 s`).
   * Verify clipped boxes (`bottom = 0.99` or `top = 0.01`) and extreme outliers (child / tall truck) are rejected or Huber-damped without corrupting `hCamEstM`.
2. **[NEW] `SemanticDepthFusionTest.kt`:**
   * Verify IVW produces lower error than either IPM or Size-Prior alone under `±1.5°` pitch jitter.
   * Verify graceful fallback to $Z_{\text{size}}$ when phone is held level/upward (`pitch = -2°`, where pure IPM returns `null`).
3. **Build & Test Gate:** `./gradlew testDebugUnitTest assembleDebug` (`BUILD SUCCESSFUL`).

### 7.2 Manual On-Device Verification (`SM-M325F`)
1. **Pitch Tilt Stability Test:** Stand `5 m` and `10 m` from a parked car or colleague in `Handheld (Auto)` mode; smoothly tilt the phone from `+15°` down to `0°` level and roll `±15°`. Verify reported distance stays steady within `±15%` instead of jumping wildly or dropping out.
2. **Crouch / Raise Height Test:** Stand at chest height (`~1.35 m`), let `H` converge, then crouch to knee height (`~0.75 m`) while keeping a person/car in view: verify `H` adapts downward smoothly over `~3–5 s`.
3. **Mounted Regression Check:** Switch back to `Mounted` mode and verify zero IMU sensor wakeups and exact Phase 2 calibrated radar-frame behavior.
