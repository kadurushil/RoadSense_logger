# RoadSense Vision Branch — Technical Specification: On-Device Vehicle Detection, IPM Tracking & Radar–Camera Sensor Fusion

> **Spec ID:** `122`  
> **Branch:** `Vision`  
> **Target Device Baseline:** Samsung Galaxy M32 (`SM-M325F`, Mali-G52 MC2, Android 13 / SDK 33, `minSdk = 28`)  
> **Purpose:** Technical blueprint for real-time, toggleable on-device vehicle detection, Inverse Perspective Mapping (IPM) monocular tracking, and Radar–Camera track fusion to improve Forward Collision Warning (FCW) confidence and suppress stray radar tracks.  
> **Mirrored Workspace Copy:** [122_spec_on_device_vision_ipm_sensor_fusion.md](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/122_spec_on_device_vision_ipm_sensor_fusion.md)

---

## 1. Objectives & Non-Negotiable Guardrails

### Core Objectives
1. **Live On-Device Vehicle Detection:** Detect road vehicles (`car`, `motorcycle`, `bus`, `truck`, `bicycle`, `person`) directly on the smartphone in real time for live CV showcase and on-device sensor fusion.
2. **Monocular IPM & Single-Camera Tracking:** Project each vehicle's ground contact point onto the road plane ($Z = 0$) using RoadSense's calibrated 6-DOF extrinsics and track `[x, y, vx, vy]` smoothly in metric vehicle coordinates.
3. **Radar–Camera Track Fusion:** Associate single-camera tracks with 20 Hz TI AWR1843BOOST `RadarTrack`s to:
   - **Boost FCW Confidence:** Require multi-sensor agreement (`CONFIRMED_FUSED`) for high-confidence FCW alerts inside camera FOV.
   - **Suppress Stray / Ghost Radar Tracks:** Identify stationary clutter, guardrail multipath, or overhead signs inside camera FOV that have zero visual vehicle correspondence across consecutive frames.

### Non-Negotiable Engineering Guardrails
- **Toggleable & Zero-Interference:** Vision inference MUST be toggleable ON/OFF in the UI (`OFF` by default during endurance data-logging drives) and MUST NEVER drop `30 FPS` `MediaRecorder` H.264 frames, `3.125 Mbps` Radar UART packets, or `200 Hz` IMU samples.
- **Thermal Self-Preservation:** Respect `ThermalMonitor` thresholds—auto-throttle inference cadence (`10 Hz -> 5 Hz`) on `LIGHT` thermal status and **auto-pause** inference on `MODERATE` (`>= 43°C`) or higher so the `48°C` recording cutoff is never triggered prematurely by AI load.
- **Zero Per-Frame GC Pressure:** Pre-allocate `ByteBuffer` tensors, YUV/RGB scratch buffers, and Kalman matrices outside the frame loop.

---

## 2. Model Exploration & Android Optimization Strategy

We are **not locked** into `yolo26n.pt` on Android. Smartphone GPUs (`Mali-G52 MC2`) and mobile NPUs behave very differently from desktop CUDA GPUs—anchor-free YOLO heads with `DFL` / `Concat` / `Transpose` layers often fall back partially to CPU, whereas TFLite-native architectures compile cleanly onto NNAPI/GPU/XNNPACK.

### Candidate Model Comparison (Targeting `SM-M325F`)

| Candidate Model | Input Size | Quantization | Est. Size | Expected Latency (`SM-M325F`) | Pros | Cons / Risks |
| :--- | :---: | :---: | :---: | :---: | :--- | :--- |
| **1. MobileNetV3-SSD / SSDLite** | `320×320` | INT8 TFLite | `~2.5–3.2 MB` | **`10–18 ms`** (15–25 FPS cap) | Fastest CPU/GPU execution; built-in `TFLite_Detection_PostProcess` NMS op; tiny thermal footprint | Lower recall on small/distant (`>35 m`) vehicles & two-wheelers |
| **2. EfficientDet-Lite0 / Lite1** | `320×320` / `384×384` | INT8 TFLite | `~4.4–5.8 MB` | **`18–32 ms`** | Official Google LiteRT/TFLite Task Vision support; strong GPU/NNAPI compatibility; clean NMS metadata | BiFPN slightly heavier than MobileNet-SSD; weaker tiny-object AP than YOLO |
| **3. YOLO11n / YOLOv8n / YOLO26n** | `320×320` / `416×416` | INT8 TFLite or ONNX | `~2.8–3.6 MB` | **`25–55 ms`** | Best small/distant vehicle recall; matches PC `tools/vision/` (`yolo26n.pt`) class behavior | `SiLU` + `DFL` + transpose output heads can hit GPU delegate fallbacks; requires custom Kotlin/JNI NMS |
| **4. NanoDet-Plus (`m-1.5x`)** | `320×320` / `416×416` | INT8 NCNN / TFLite | `~1.8–2.5 MB` | **`12–22 ms`** | Ultra-light anchor-free ShuffleNetV2 backbone built specifically for ARM mobile CPUs | Requires NCNN/ONNX packaging or custom TFLite export + custom Indian-class fine-tuning |

### Recommended Runtime & Delegate Strategy
- **Primary Runtime:** **LiteRT / TensorFlow Lite (`org.tensorflow:tensorflow-lite` + `gpu` + `support`)** with an internal `VisionDetector` interface so we can hot-swap `.tflite` models from `assets/models/` without changing tracking, IPM, or fusion code.
- **Execution Delegate Fallback Order:**
  1. **XNNPACK 4-thread CPU** (`INT8` models are often *faster* and *cooler* on mid-range `Mali-G52` via ARM NEON `sdot`/XNNPACK than GPU delegate with FP16 dequantization!).
  2. **TFLite GPU Delegate v2** (benchmarked against XNNPACK per device during Phase 0—keep whichever has lower `latency × thermal_rise`).
  3. Avoid `NNAPI` as blind default on Exynos/MediaTek Android 13 unless verified in Phase 0, as driver-specific op fallbacks can add hidden copy overhead.

---

## 3. System Architecture (6-Stage On-Device Pipeline)

```text
Camera2 (30 FPS Hardware)
   ├──► Persistent SurfaceView (Preview HWC - 0ms copy)
   ├──► MediaRecorder Surface  (MP4 H.264 - 0ms copy)
   └──► VisionImageReader (640x360 YUV_420_888, maxImages=2, drop-if-busy)
             │  [monoNs = CaptureResult/Image.timestamp]
             ▼
   [1. Preprocessor] ──► Native/GLSL YUV->RGB + Letterbox Resize (pre-allocated ByteBuffer)
             │
             ▼  (Throttled 5-10 Hz, Thermal-Guarded)
   [2. VisionDetector] ─► Selected Tiny INT8 Model (Car, Moto, Bus, Truck, Person)
             │
             ▼
   [3. VisionIpmProjector] ─► Uses CalibrationParameters + CameraIntrinsics + IMU ΔPitch
             │                Projects box bottom-center (u, v) -> Ground (x_m, y_m, σ_y)
             ▼
   [4. VisionTrackManager] ─► 2D Ground-Plane Kalman Tracker [x, y, vx, vy]
             │                Predicts smooth 20-30 Hz boxes between AI inference ticks
             ▼
   [5. RadarVisionFusionEngine] ◄── 20 Hz RadarFrame (RadarTrack[])
             │  Associates (x, y) Mahalanobis + Image Reprojection IoU
             │  Tags: CONFIRMED_FUSED | RADAR_ONLY_UNVERIFIED | VISION_ONLY
             ▼
   [6. FusionFcwEvaluator + UI Overlay]
             ├──► Suppressed stray radar clutter inside camera FOV
             ├──► High-confidence Fused FCW Alert (TTC + Corridor + Visual Class)
             └──► Live SBS / Fullscreen Camera Canvas Overlay
```

---

## 4. Detailed Module Specifications

### 4.1 Non-Blocking Camera Frame Tap (`camera/VisionFrameTap.kt` & `CameraEngine.kt`)
- **Surface Budget Check:** Verify `CameraCharacteristics.INFO_SUPPORTED_HARDWARE_LEVEL` supports 3 concurrent outputs (`Preview` + `MediaRecorder` + `640×360 YUV_420_888 ImageReader`) when Vision is toggled ON. If Vision is **OFF**, do **not** attach the 3rd `ImageReader` surface at all (`0` HAL overhead).
- **Drop-When-Busy Gate:**
  - `ImageReader.setOnImageAvailableListener` acquires `reader.acquireLatestImage()` on a dedicated `Vision-Grab` thread.
  - Checks `if (!isVisionEnabled || isThermalPaused || isInferenceBusy.get()) { image.close(); return }`.
  - Extracts `YUV_420_888` planes + `image.timestamp` (synchronized monotonic nanoseconds) into a pre-allocated buffer before calling `image.close()` immediately, keeping `ImageReader` buffer turnaround `< 2 ms`.
- **Fast YUV → RGB + Letterbox Resize:**
  - Use a lightweight Kotlin/JNI (`libyuv` or fixed-point NEON loop) or OpenGL ES FBO shader to convert & letterbox `640×360` directly into the `320×320` / `416×416` tensor `ByteBuffer` (`< 2 ms` target), avoiding Android `Bitmap` allocations per frame.

### 4.2 Inverse Perspective Mapping (`fusion/engine/VisionIpmProjector.kt`)
RoadSense's existing [SpatialProjectionEngine.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/fusion/engine/SpatialProjectionEngine.kt) maps 3D radar ground coordinates `(xRadar, yRadar, 0)` → image `(u, v)`. **`VisionIpmProjector`** performs the exact mathematical inverse (matching [ground_plane_projector.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/vision/geometry/ground_plane_projector.py)):

1. **Bottom-Center Contact Point:** For each detection box `(x1, y1, x2, y2)` in normalized/stream coordinates, take the road contact pixel:
   $$u_b = \frac{x_1 + x_2}{2}, \qquad v_b = y_2$$
2. **Camera Ray Normalization:** Using runtime intrinsics $(f_x, f_y, c_x, c_y)$ from [CameraIntrinsicsProvider.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/fusion/engine/CameraIntrinsicsProvider.kt):
   $$\mathbf{d}_{\text{cam}} = \begin{bmatrix} (u_b - c_x)/f_x \\ (v_b - c_y)/f_y \\ 1 \end{bmatrix}$$
3. **Rotate Into Radar/Vehicle Frame:** Apply the inverse 3×3 extrinsic rotation $R^T$ (from [CalibrationParameters.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/fusion/model/CalibrationParameters.kt): `effectivePitchDeg + imuPitchDeltaDeg`, `effectiveYawDeg`, `rollDeg`):
   $$\mathbf{d}_{\text{world}} = R^T \mathbf{d}_{\text{cam}} = [d_x, d_y, d_z]^T$$
4. **Ground Plane Intersection ($Z_{\text{radar}} = 0$):**
   Let $H_{\text{eff}} = \text{radarHeightM} + \text{heightOffsetM}$ (camera height above ground, or relative to radar plane). Note in `SpatialProjectionEngine`'s coordinate convention (`z0 = yRadar - setbackM`, `y0 = targetHeightM - heightOffsetM`, forward = `z_cam` when level):
   - Solve ray parameter $t > 0$ where the ray intersects the vehicle ground plane ($Z_{\text{ground}} = -\text{radarHeightM}$ relative to radar, or $0$ relative to road).
   - Reject rays pointing near/above the horizon ($t \le 0$ or $y_{\text{ground}} > 75\text{ m}$ or $y_{\text{ground}} < 1.5\text{ m}$).
5. **Quadratic Range Uncertainty ($\sigma_y$):**
   $$\sigma_y(y) \approx \frac{y^2}{f_y \cdot H_{\text{cam}}} \cdot \sigma_v$$
   Passing $\sigma_y$ downstream prevents noisy long-range monocular estimates from pulling tight short-range radar associations off-target.

### 4.3 Single-Camera Ground-Plane Tracker (`vision/tracking/VisionTrackManager.kt`)
- **State Vector (per track $i$):** $\mathbf{x}_i = [x, y, v_x, v_y]^T$ in metric ground coordinates (meters, m/s) + smoothed image bounding box `[cx, cy, w, h]`.
- **Predict Step:** Runs at UI/radar render cadence (`20–30 Hz`) over `dtSec` so visual boxes & range labels update smoothly even when neural inference runs at `5–10 Hz`.
- **Update Step:** Associates incoming detections (`5–10 Hz`) via **IoU + ground-distance cost** (greedy bipartite assignment for `N <= 20` detections in `< 0.1 ms`).
- **Track Lifecycle:**
  - `TENTATIVE`: `hits < 3` (not used for FCW confirmation yet).
  - `CONFIRMED`: `hits >= 3` within last `500 ms`.
  - `COASTING`: missed `<= 400 ms` (predicts forward, decays confidence).
  - `DELETED`: missed `> 400 ms`.

### 4.4 Radar–Camera Track Fusion & Stray-Track Rejection (`fusion/engine/RadarVisionFusionEngine.kt`)

At each `RadarFrame` (`20 Hz`, timestamp `radarMonoNs`):
1. **Temporal Alignment:** Project all active `CONFIRMED` / `COASTING` vision tracks to `radarMonoNs` using $\Delta t = (t_{\text{radar}} - t_{\text{vision}}) \times 10^{-9}$. (Skip fusion if $|\Delta t| > 350\text{ ms}$).
2. **Association Score (2-Domain Gate):**
   - **Metric Ground Gate:** Squared Mahalanobis-like distance:
     $$d^2_{\text{ground}} = \frac{(x_{\text{rad}} - x_{\text{vis}})^2}{\sigma_{x,\text{rad}}^2 + \sigma_{x,\text{vis}}^2} + \frac{(y_{\text{rad}} - y_{\text{vis}})^2}{\sigma_{y,\text{rad}}^2 + \sigma_{y,\text{vis}}^2}$$
   - **Image Reprojection Gate:** Project `(radarTrack.x, radarTrack.y)` into image space via `SpatialProjectionEngine.project2DRadarToScreen` and verify the projected point falls inside (or within `15%` padded margin of) the vision bounding box.
3. **Track Classification Output (`FusedTrack`):**

| Fusion Status | Condition | FCW & Display Behavior |
| :--- | :--- | :--- |
| **`CONFIRMED_FUSED`** | Radar track + Vision vehicle match across `>= 2` frames | **Highest confidence.** Eligible for full FCW Stage 1/2 alert; renders fused box + radar distance/speed badge. |
| **`RADAR_CLUTTER_SUPPRESSED`** | Radar track sits inside camera FOV (`|az| < HFOV/2 - 6°`, `4m <= y <= 35m`, clear daylight/active vision) for `>= 8` frames (`~400 ms`) with **0** vision vehicle matches | **Stray-track filter active.** Excluded from audible/critical FCW warnings; optionally rendered dimmed in diagnostic debug mode. |
| **`RADAR_ONLY_PASSIVE`** | Radar track is outside camera FOV, beyond reliable vision range (`> 35–40 m`), or Vision is OFF / thermally paused / dark | Preserves baseline radar-only behavior (graceful fallback—never breaks radar-only detection at night or long range). |
| **`VISION_ONLY`** | Confirmed camera vehicle with no matching radar track | Tracked visually with monocular IPM range/TTC (`~` approximate badge); never triggers radar-grade hard AEB/FCW alone without radar confirmation, or triggers soft visual pre-alert only if configured. |

---

## 5. UI, Controls & Optional Logging Integration

1. **Non-Intrusive Toggle:**
   - Add an `"AI Vision"` chip/toggle in `SbsDashboardCard` / `FullscreenCameraPreview` (`OFF` by default when starting endurance logging; user can toggle ON live anytime).
   - Auto-displays live HUD pill when active: `AI: 8.2 FPS (24 ms) | 3 Cars | Fused`.
2. **Overlay Rendering:**
   - Reuse direct-canvas rendering (zero Compose recomposition per frame) to draw:
     - Vehicle bounding box + class label (`Car`, `Bike`, `Truck`) + IPM range (`14.2m`)
     - Color-coded fusion ring (`Green` = `CONFIRMED_FUSED`, `Amber` = `VISION_ONLY`, `Dim Gray` = suppressed stray radar track in diagnostics)
     - Fused FCW highlight banner when a `CONFIRMED_FUSED` in-corridor target drops below TTC threshold (`< 2.5 s`).
3. **Optional Logging (`vision/vision_tracks.csv`):**
   - Only written when Vision is enabled during an active recording session; uses the same bounded `CountDownLatch` drain pattern (`P0-4`) on `stop()`.
   - Leaves `camera_video.mp4` and `radar_frames.bin` untouched so existing MCAP converters remain 100% compatible.

---

## 6. Phased Implementation Roadmap (`Vision` Branch)

| Phase | Milestone | Key Deliverables | Exit / Acceptance Gate |
| :---: | :--- | :--- | :--- |
| **Phase 0** | **Model Selection & Benchmark** | Small Android benchmark harness testing `MobileNetV3-SSD`, `EfficientDet-Lite0`, and `YOLO11n/26n` (INT8 TFLite, XNNPACK vs GPU delegate) on `SM-M325F`. | Select winning model with `< 35 ms` latency, `< +2°C` rise over 5 min bench run, and acceptable vehicle recall. |
| **Phase 1** | **Non-Blocking Vehicle Detector** | `VisionFrameTap` (`CameraEngine`), `VisionDetector` TFLite wrapper, pre-allocated buffers, `AI Vision` UI toggle + thermal auto-pause, live bounding boxes. | Zero `MediaRecorder` drops (`>= 29.5 FPS` video), `0` Radar UART drops, `0` UI `FrameMetrics` regression when OFF. |
| **Phase 2** | **IPM & Single-Camera Tracker** | `VisionIpmProjector` (6-DOF raycast + $\sigma_y$ model + optional IMU pitch stabilization) + `VisionTrackManager` (2D ground Kalman tracker) + unit tests against `ground_plane_projector.py`. | Ground range error `< 12%` at `5–25 m` on static/moving test targets; smooth `20–30 Hz` tracked display. |
| **Phase 3** | **Radar–Camera Fusion & FCW Gate** | `RadarVisionFusionEngine`, `CONFIRMED_FUSED` vs `RADAR_CLUTTER_SUPPRESSED` stray-track filter, `FusionFcwEvaluator`, diagnostic toggle (`Raw Radar` vs `Fused`). | Verified rejection of static indoor/roadside stray radar tracks in FOV while preserving `100%` real vehicle FCW triggers. |
| **Phase 4** | **Optional Logging & Road Validation** | Optional `vision/vision_tracks.csv` writer + `SessionWriterDrainTest` coverage + road-test validation comparing on-device fused tracks vs PC `tools/vision/` offline benchmark. | Clean `GOLD` sessions on road rides with AI Vision toggled both ON and OFF. |
