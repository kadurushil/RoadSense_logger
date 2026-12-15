# Plan #130: AWR1843 Point-Cloud Characterization, Standalone Perception Tracker & Auto-Labeled Radar ML Pipeline

> **Document ID:** `130` | **Subsystem:** `07_PERCEPTION_AND_VALIDATION`  
> **Execution Scope:**  
> - **Part 1 (Active Focus Now):** Phase 1 (Radar Characterization + Vision-Guided Test 0) → Phase 2 (Standalone Dual-Path Tracker `tools/radar_perception_core/`) → Phase 3 (Real-Time Zero-GC Kotlin Engine in RoadSense).  
> - **Part 2 (Future Roadmap — Preserved Here):** Phase 4 (Cross-Modal Auto-Labeler + Radar-Only ML Object Detector + Automated Onboard MCU V&V Suite).

---

## Goal Description

The TI AWR1843BOOST onboard tracking module (Cortex-R4F C firmware generated from the MATLAB/Python IMM-JPDA codebase in `D:\GITLAB\CAN_unified_radar_tracker_py`) struggles with stationary objects, foliage/signboard clutter, multipath reflections, and far-field elevation (`z`) scatter.

**Strategic Two-Part Objective:**
1. **Part 1 — Near-Term Real-Time Perception (Active Now):** Empirically characterize the AWR1843BOOST DSP's exact point-cloud physics, build a **standalone, sensor-calibrated, dual-path radar perception tracker** (`tools/radar_perception_core/`), and port it as a zero-GC 20 Hz real-time engine inside **RoadSense** (`< 4 ms` P95).
2. **Part 2 — Long-Term Radar-Only ML & Onboard V&V Engine (Future Phase):** Combine the **standalone custom tracker** with RoadSense's existing **Camera Vision pipeline** (`tools/vision/`) to automatically generate **hours of per-point labeled radar datasets** (solving *which radar points belong to which physical object class and instance*, plus ego-compensated multi-frame stacks). Those datasets will train a **radar-only ML object detector** and serve as an automated **Validation & Verification (V&V) oracle** to benchmark and improve the low-spec onboard MCU tracker.

---

### Forensic Diagnosis: Why the Onboard Tracker Fails (Root Causes in `CAN_unified_radar_tracker_py`)

Direct inspection of `D:\GITLAB\CAN_unified_radar_tracker_py\src\radar_tracker\` revealed six concrete structural bottlenecks:

| Symptom Observed | Exact Root Cause in Onboard / Reference Tracker | File Reference |
| :--- | :--- | :--- |
| **Stationary objects vanish or drift** | Explicitly drops **all** stationary clusters when ego speed $\le 0.5\text{ m/s}$ (`abs(mean_vr) < 0.5`); drops all static inliers outside a narrow box (`X ∈ [-5, 5] m`, `Y ∈ [0.5, 50] m`); sets `trackStationary = False`; predicts surviving static tracks with a **CV velocity filter** instead of world-locked ego odometry. | `extract_cluster_features.py` (L121–126), `preprocess_point_cloud.py` (L42–46), `Configuration_cfg.py` (L196), `imm_predict_static.py` |
| **Far-field vehicles shatter / drop** | `perform_dbscan_flow.py` passes raw `pz` into `myDBSCAN.py`, which computes **isotropic 3D Euclidean distance** (`dx² + dy² + dz² ≤ 3.0²`). AWR1843BOOST has only 2 virtual elevation channels (~15–20° beamwidth), so far-field Z-scatter ($\pm 5\text{–}15\text{ m}$) breaks single targets apart. | `perform_dbscan_flow.py` (L50–55), `myDBSCAN.py` (L56–62) |
| **Near-field merges & signboard starvation** | Fixed isotropic `epsilon_pos = 3.0 m` merges adjacent targets near the bumper and splits targets at range. `MAX_POINTS_CLUSTERING = 80` caps dense frames by **raw SNR**, allowing bright metallic signboards/guardrails to evict weaker vehicles and VRUs before clustering. | `preprocess_point_cloud.py` (L74–90), `get_tunable_config.py` (L98) |
| **Multipath filter kills real targets & misses real ghosts** | `detectAndFilterReflections.py` bins detections into 2 m Y-strips and **unconditionally deletes the lower-SNR cluster** whenever `|vr_i - vr_j| < 0.5 m/s`. Stationary objects or parallel vehicles share Doppler, so a bright signboard deletes a parked car—while mirror/double-bounce ghosts pass untouched. | `detectAndFilterReflections.py` (L33–75) |
| **Foliage & signboards trigger false tracks** | Height filtering is disabled (`RADAR_HAS_ELEVATION = 0.0`) because raw `avgHeight` lacks range-dependent Z variance weighting. The antenna-gain-compensated RCS + SNR-variance foliage classifier designed in `docs_archive/snr_rcs.md` was never integrated into the live tracker. | `filterClustersByHeight.py`, `get_tunable_config.py` (L139), `docs_archive/snr_rcs.md` |
| **Standstill jitter fakes moving tracks** | `EGO_STOP_STATE_DOPPLER_THRESHOLD = 0.05 m/s` is narrower than AWR1843's Doppler bin / static jitter floor, flagging jittering reflections and fluttering leaves at standstill as dynamic outliers. | `evaluate_point_outliers.py` (L54–56), `get_tunable_config.py` (L35) |

---

## User Review Required

> [!IMPORTANT]
> **Aligned Strategic Decisions & Engineering Guardrails**
> 1. **Ego-Motion Tiering:** Perception operates strictly on TLV 1 raw radar point clouds, with tiered ego-motion assist: **VCU CAN (TLV 5)** → **Phone 200 Hz IMU + Radar Doppler RANSAC** → **Pure Radar Doppler RANSAC + ZUPT**.
> 2. **Dual-Path Perception:** Separate **Static Environment** (ego-compensated 2D Evidential Occupancy Grid + Clutter Classifier + Static Objects) from **Dynamic Road Users** (GTRACK Point-to-Track Allocation + Polar 2D DBSCAN + 2-Model IMM-EKF + Bayesian Existence), plus a **Static-to-Dynamic Promotion** hook for perpendicular/slow-creeping targets with near-zero radial Doppler.
> 3. **Vision-Guided Automated Characterization (Test 0):** Leverage the **11+ existing `tools/vision/output/json/*_vision_tracks.json` datasets** (containing `bbox_2d`, `class_name`, `position_3d`, `dimensions_3d`, `camera_extrinsics`, and `timestamp_mono_ns`) to automatically label and profile how different object classes & sizes look to the AWR1843 across range (`truck @ 60m` vs. `person/motorcycle @ 10m` vs. in-FOV non-vehicle clutter).
> 4. **Single-Source Coordinate Contract & Firmware Binding:**
>    - **Radar Sensor Frame (TLV 1):** `+X` Right, `+Y` Forward (boresight), `+Z` Up; azimuth $\theta = \text{atan2}(x, y)$ (positive right); Doppler $v_r < 0$ approaching, $v_r > 0$ receding.
>    - **Vision Frame (`tools/vision/`):** `+X_fwd` Forward, `+Y_left` Left, `+Z_up` Up. All cross-modal bridges explicitly convert $(x_{\text{rad}}, y_{\text{rad}}) \leftrightarrow (y_{\text{left}} = -x_{\text{rad}}, x_{\text{fwd}} = y_{\text{rad}})$.
>    - **Firmware Binding:** `radar_sensor_profile.json` records TLV 7 (`dssVersion`, `mssVersion`, `trackingVersion`) so chirp/CFAR firmware changes never silently invalidate calibrated thresholds.
> 5. **Phase-Gated Execution:** Execute **Part 1 / Phase 1 only** first (Characterization Toolkit + Vision-Guided Test 0 + 7-Test Field Protocol) and review empirical findings together before locking Phase 2–3 parameters.

---

## End-to-End Architecture (Part 1: Real-Time Perception + Part 2: Auto-Labeling & ML)

```mermaid
flowchart TD
    RAW["TLV 1 Raw Point Cloud (x, y, z, vr, snr)"] --> EGO["Stage 0: Tiered Ego-Motion (CAN TLV5 -> Phone 200Hz IMU + RANSAC -> ZUPT)"]
    CAN["Optional TLV 5 CAN + Phone 200Hz IMU"] --> EGO
    PROF["radar_sensor_profile.json (Phase 1 Empirical Curves + TLV 7 Hash)"] --> PHYS

    EGO --> PHYS["Stage 1: Physics Preprocessor (Polar Noise, Z-Trust Weight, Calibrated RCS, Geometric Multipath)"]
    RAW --> PHYS

    PHYS --> SPLIT{"Motion & Multipath Partition"}

    SPLIT -->|"Static Points"| GRID["Stage 2A: Ego-Compensated 2D Evidential Occupancy Grid (120x160 @ 0.5m)"]
    GRID --> CLUT["Cell Clutter Classifier (Foliage / Overhead Sign / Guardrail / Static Obstacle)"]
    CLUT --> CCL["Connected-Components World-Anchored Static Objects"]
    CCL -.->|"Cross-Cell Motion Promotion"| UPD

    SPLIT -->|"Dynamic Points"| ALLOC["Stage 2B-1: GTRACK Point-to-Track Polar Mahalanobis Allocation"]
    ALLOC -->|"Allocated"| UPD["Stage 2B-3: 2-Model IMM-EKF (CV + CA/CT) + Polar Update + Extent"]
    ALLOC -->|"Unallocated"| PDB["Stage 2B-2: Polar Range-Adaptive 2D DBSCAN (R, theta, vr; NO raw Z)"]
    PDB --> INIT["New Track Spawner (Bayesian Existence + Displacement Guard)"]
    INIT --> UPD

    CCL --> CORE["Standalone Module Output: PerceptionFrameResult (Tracks, Occupancy Grid, Per-Point Ownership, Ego Delta)"]
    UPD --> CORE

    CORE -->|"Phase 3 (Part 1): 1:1 Zero-GC Kotlin Port"| APP["RoadSense Android App (20Hz Live GL BEV + AR HUD + Dual A/B Overlay)"]
    CORE -->|"Phase 4A (Part 2 Future): Offline Non-Causal Fusion"| ALBL["Cross-Modal Auto-Labeler (2D Vision Frustum + Radar Range/Doppler Lock + RTS Smoother)"]
    VIS["Existing Vision Pipeline (tools/vision/ YOLO26 + Extrinsics)"] --> ALBL

    ALBL --> DS["Labeled Radar Point-Cloud Dataset (Multi-Frame Stacked Parquet/NPZ, Per-Point Class & Instance IDs)"]
    DS --> ML["Phase 4B (Part 2 Future): Radar-Only ML Object Detector (PointNet++ / Pillar-Radar)"]
    ML --> VNV["Phase 4C (Part 2 Future): Automated V&V Oracle (Benchmarks Low-Spec AWR1843 Onboard TLV 3 Tracker)"]
    ALBL --> VNV
```

---

## Proposed Changes

---

# PART 1: Near-Term Real-Time Perception (Active Execution)

Execution is gated into 3 sequential phases for Part 1. Upon plan approval, we execute **Phase 1 only** first, inspect the empirical findings from both Vision-matched existing logs and controlled field tests, and lock `radar_sensor_profile.json` before implementing Phase 2 and Phase 3.

---

### Phase 1: Radar Point-Cloud Characterization & Automated Vision-Guided Profiling — *Execute First*

The objective of Phase 1 is to document the exact physical behavior of our AWR1843BOOST DSP into a formal **Radar Behavior Specification** and machine-readable `radar_sensor_profile.json`.

#### 1.1 Standardized Radar Characterization Field Protocol & Behavior Document

#### [NEW] [RADAR_CHARACTERIZATION_TEST_PROTOCOL.md](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/RADAR_PROCESSING/RADAR_CHARACTERIZATION_TEST_PROTOCOL.md)
Field-ready experimental protocol + living radar behavior documentation template covering:

- **Test 0 — Automated Vision-Guided Fleet Characterization (Zero Fieldwork — Immediate):**
  - Automatically joins `radar_frames.bin` with existing `tools/vision/output/json/*_vision_tracks.json` (e.g., `session_20261209_172815` and other synced drives) + `radar_camera_calib.json` + per-session `DynamicPitchSolver` extrinsics check.
  - Projects every raw TLV 1 radar point into camera pixel coordinates `(u, v)` (using ground-clamped $z=0$ and mid-body $z=0.9\text{ m}$ anchors to remain immune to radar Z-noise) and matches against Vision `bbox_2d` frustums + Vision 3D ground tracks.
  - **Automatically characterizes how object size & distance look to this DSP:**
    - Stratified matrix of **Object Class × Range Bin** (`truck/bus`, `car`, `motorcycle/auto`, `person` across `0–15 m`, `15–30 m`, `30–50 m`, `50–80 m`): compares point count $N_{\text{pts}}$, spatial extent $(\Delta x, \Delta y)$, $\text{RCS}_{\text{cal}}$, SNR mean/std, Z mean/scatter $\sigma_z(R)$, and Doppler spread (answering *"How does a large truck at 55 m look vs. a small motorcycle/pedestrian at 8 m?"*).
    - Contrasts **Vision-Matched Vehicle/VRU Points** vs. **In-FOV Unmatched Points** (foliage, signboards, guardrails, road bounce, multipath ghosts) to empirically quantify feature separability before manual labeling.
    - Mines all 11 existing `logs/session_*` folders for standstill windows, Z-scatter vs. range, and onboard TLV 3 failure modes.
- **Test 1 — Static Reference & Distance Ladder (Standstill Jitter, Bias & Z-Trust Curve):**
  - Radar stationary in open lot; known metallic target at **5 m, 10 m, 20 m, 35 m, 50 m, 70 m**.
  - Measures empirical $\sigma_R(R)$, $\sigma_\theta(R, \text{SNR})$, $\sigma_z(R, \text{SNR})$ (exact Z-trust cutoff), standstill Doppler jitter distribution $\sigma_{v_r,\text{static}}$ & 99.5th ceiling, and spatial jitter.
- **Test 2 — Azimuth Sweep (Antenna Gain Pattern & FOV Edge Distortion):**
  - Smooth sweep across $-55^\circ \dots +55^\circ$ against an isolated pole/reflector at $12\text{–}15\text{ m}$.
  - Fits empirical two-way azimuth antenna roll-off $2 G_{\text{dB}}(\theta)$ and checks FOV-edge angle distortion.
- **Test 3 — Controlled Clutter Zoo Taxonomy:**
  - Short synced Radar+Camera clips of isolated: **(3A) Windy Foliage/Leaves**, **(3B) Metallic Roadside Signboards & Poles**, **(3C) Overhead Gantries/Bridges (60 m → 0 m approach)**, and **(3D) Reference Parked Car / 2-Wheeler / Pedestrian**.
  - Captures ground-truth feature signatures for non-vehicle clutter classes that COCO YOLO doesn't detect (leaves, guardrails, overhead gantries, signboards).
- **Test 4 — Multipath & Ghosting Stress Test:**
  - Driving beside metallic guardrails/concrete dividers with a lead car, plus large truck/underpass approaches.
  - Quantifies mirror-wall, double-bounce ($2R, 2v_r$), road-bounce wake, and azimuth-sidelobe ($\Delta R, \Delta v_r, \Delta\text{SNR}$) signatures.
- **Test 5 — Dynamic Resolution, Tangential Cross-Traffic & Velocity Aliasing:**
  - Closely passing vehicles (CFAR merge threshold), perpendicular crossing targets (near-zero Doppler dynamic targets), and high-speed closing targets (`extendedMaxVelocity` unwrapping checks).
- **Test 6 — Ego-Motion & Standstill-to-Move Transition (CAN vs. IMU+RANSAC vs. Radar-Only):**
  - Stop-and-go creep (`0 -> 5 -> 30 -> 0 km/h`) + tight turns/U-turns.

---

#### 1.2 Automated PC Point-Cloud Characterization Toolkit (`tools/radar_characterization/`)

#### [NEW] [session_reader.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_characterization/session_reader.py)
- Fast NumPy-backed parser for `radar_frames.bin` (TLV 1–7, exact parity with `RadarTlvDecoder.kt`), synchronized `imu/imu_frames.csv`, `gnss/gnss_fixes.csv`, `radar_camera_calib.json`, `session_metadata.json`, and optional Vision track JSONs (`tools/vision/output/json/*_vision_tracks.json`).
- Computes polar coordinates $(R, \theta, \phi)$, `xyzQFormat` quantization floors, and nearest-timestamp monotonic alignment (`timestamp_mono_ns`) between radar frames, IMU samples, and vision frames.

#### [NEW] [vision_radar_profiler.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_characterization/vision_radar_profiler.py)
- Dedicated **Test 0 Vision-Guided Auto-Characterization Engine**:
  - Uses calibrated `camera_extrinsics` (with optional `DynamicPitchSolver` pitch check) to project raw TLV 1 points (ground $z=0$ and mid-body $z=0.9\text{ m}$ anchors) into the 2D camera image (`bbox_2d`).
  - Associates radar points to Vision tracks via **Dual-Domain Gating**: 2D image frustum overlap (`bbox_2d` with configurable padding) + range consistency gate.
  - Tags each point as `MATCHED_<CLASS>`, `IN_FOV_UNMATCHED`, or `OUT_OF_CAMERA_FOV` (`IGNORE = -1`).
  - Generates **Class × Range Signature Matrices** (`large far` vs. `small near` point count, RCS, SNR mean/std, spatial spread, Z-spread, Doppler spread) and exports a prototype **auto-labeled point table** (`parquet`/`npz`).

#### [NEW] [analyzers.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_characterization/analyzers.py)
Physics analyzers emitting quantitative JSON + PNG/HTML dashboards:
1. **`analyze_z_trust_vs_range()`**: Fits $\sigma_z(R)$ and IQR curves across range & SNR bins; computes Z-trust weight $w_z(R)$; measures onboard `myDBSCAN` 3D `dz²` cluster-shattering rate.
2. **`analyze_standstill_jitter()`**: Auto-detects standstill segments; tracks persistent static reflectors in polar cells to quantify $\sigma_{v_r,\text{static}}$, 99.5th Doppler jitter floor, and $(\Delta R, \Delta\theta)$ spatial jitter.
3. **`analyze_rcs_and_antenna_pattern()`**: Fits two-way azimuth antenna roll-off $2 G_{\text{dB}}(\theta)$ and checks $R^{-4}$ RCS scaling across range.
4. **`analyze_clutter_zoo()`**: Compares 10D physical feature distributions across Vision-matched classes + Test 3 controlled clutter clips.
5. **`analyze_multipath_signatures()`**: Quantifies empirical $\Delta\text{SNR}, \Delta R, \Delta v_r$ signatures for sidelobes, double-bounce ($2R, 2v_r$), mirror-wall, and wake ghosts.
6. **`analyze_ego_motion_and_residuals()`**: Benchmarks Pure-Radar RANSAC and Phone-IMU+RANSAC against TLV 5 VCU CAN truth; plots static-vs-dynamic world radial velocity residuals.
7. **`audit_onboard_tlv3_failures()`**: Quantifies onboard TLV 3 baseline recall, stationary dropout, fragmentation/ID switches, and false-positive rate against Vision tracks.

#### [NEW] [run_characterization.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_characterization/run_characterization.py)
- CLI entry point supporting `--session`, `--fleet logs/`, `--vision-dir tools/vision/output/json/`, and `--clutter-manifest`.
- Outputs diagnostic dashboards, a human-readable **Radar Behavior Summary Report**, and **`radar_sensor_profile.json`** (bound to TLV 7 firmware version).

---

### Phase 2: Standalone Dual-Path Radar Perception Module (`tools/radar_perception_core/`) — *After Phase 1 Sign-Off*

Designed explicitly as a **clean, decoupled, reusable Python library** with zero dependency on Android UI, Flask dashboards, or Foxglove—serving simultaneously as: (a) the reference implementation for Phase 3 Kotlin porting, (b) the radar backbone of Part 2's Auto-Labeler, and (c) a standalone research/replay perception engine.

#### Module Interface Contract (Built for Tracking + ML Point Ownership)
Every `process_frame()` call returns an immutable `PerceptionFrameResult` containing:
- `ego_state`: `(vx, vy, omega_z, is_standstill, source_tier, delta_x, delta_y, delta_yaw)` — directly powers ego-compensated multi-frame point stacking.
- `point_annotations` (length $N$, 1:1 aligned with raw TLV 1 points): `world_vr_mps`, `calibrated_rcs_db`, `z_trust_weight`, `motion_class` (`STATIC`, `DYNAMIC`, `JITTER_AMBIGUOUS`), `multipath_flag` (`NONE`, `SIDELOBE`, `DOUBLE_BOUNCE`, `MIRROR_WALL`, `WAKE`), `assigned_track_id` (`-1` or exact Track ID), and `clutter_class_hint`.
- `dynamic_tracks` & `static_objects`: Unified tracks with position, velocity, acceleration, covariance, extent `(L, W, yaw)`, `existence_prob`, `rcs_mean`, and constituent `point_indices`.
- `occupancy_grid`: $120 \times 160$ @ $0.5\text{ m}$ evidential grid with per-cell log-odds, semantic clutter class, and extracted guardrail boundaries.

#### Standalone Package Files (`tools/radar_perception_core/`)
- #### [NEW] `profile.py`: Loads and validates `radar_sensor_profile.json`.
- #### [NEW] `ego_motion.py`: Tiered CAN → Phone IMU + Doppler RANSAC → Pure Radar RANSAC + ZUPT standstill lock (using gyro + CAN/RANSAC rather than raw accel magnitude so road grade/braking pitch doesn't break ZUPT).
- #### [NEW] `physics_preprocessor.py`: Polar noise model, Z-trust weights, antenna-calibrated $\text{RCS}_{\text{cal}}$, world radial velocity, and non-destructive geometric multipath tagger.
- #### [NEW] `occupancy_grid.py`: Ego-compensated 2D Log-Odds grid + per-cell running RCS/SNR-var/weighted-Z/micro-Doppler statistics + semantic clutter classifier + CCL world-anchored static object extractor + cross-cell motion promotion for zero-Doppler crossing targets.
- #### [NEW] `polar_dbscan.py`: 2D range-adaptive polar/Doppler DBSCAN (strictly $(R, \theta, v_r)$ — zero raw Z!) for unallocated dynamic points.
- #### [NEW] `gtrack_dynamic_tracker.py`: GTRACK point-to-track polar Mahalanobis allocation (1-point far-field track retention!), 2-model CV/CA-CT 6D IMM-EKF with Joseph update, Bayesian log-odds existence probability, displacement consistency guard, and motion-aligned extent estimation.
- #### [NEW] `engine.py` & `replay_benchmark.py`: Clean `RadarPerceptionEngine` facade + head-to-head replay harness scoring **Custom Tracker vs. Onboard TLV 3** against Vision tracks and exporting Dual-Tracker Foxglove `.mcap` files.

---

### Phase 3: Real-Time Zero-GC Kotlin Integration Inside RoadSense — *After Phase 2 Beats KPI Gates*

1:1 zero-GC Kotlin port of `radar_perception_core` inside `app/src/main/java/com/bajajauto/roadsense/tracking/` (mirroring `VisionTrackManager.kt` and `RadarVisionFusionEngine.kt` conventions: pre-allocated primitive `FloatArray`/`IntArray` pools, fixed slot tables, inline 6×6 matrix math, `< 3.5 ms` P95 on Samsung SM-M325F).

- #### [NEW] `com.bajajauto.roadsense.tracking.*`
  `RadarSensorProfile.kt`, `EgoMotionEstimator.kt`, `PointPhysicsPreprocessor.kt`, `StaticOccupancyGrid.kt`, `GtrackDynamicTracker.kt`, `CustomRadarTrackerEngine.kt`.
- #### [MODIFY] [RadarFrame.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/models/RadarFrame.kt) & [DebugToggles.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/DebugToggles.kt)
  Add `TrackerSourceMode` (`ONBOARD_TLV3`, `CUSTOM_APP`, `DUAL_OVERLAY`), `bevShowOccupancyGrid`, `bevHideFoliageSignClutter`, and optional `customTracks` / `occupancyGrid` snapshot fields (100% backward compatible).
- #### [MODIFY] [RadarViewModel.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/RadarViewModel.kt)
  Feed 200 Hz `ImuManager` gyro/accel via lock-free volatile fields; execute `CustomRadarTrackerEngine` off the USB IO thread (preserving **Bug #29 zero-drop immunity**); route selected tracks to `displayPacer`, `RadarVisionFusionEngine`, and `SpatialProjectionEngine` while keeping raw `radar_frames.bin` untouched.
- #### [MODIFY] [RadarGlBevRenderer.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/gl/RadarGlBevRenderer.kt), [RadarBevPlot.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/RadarBevPlot.kt), & [ViewfinderRadarOverlay.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/ViewfinderRadarOverlay.kt)
  Render the 2D static occupancy heatmap, class/clutter tags, and live `DUAL_OVERLAY` A/B comparison (solid custom boxes vs. dashed onboard TLV 3 wireframes).
- #### [MODIFY] [convert_session_to_mcap.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/convert_session_to_mcap.py)
  Add `--custom-tracker` flag to embed `/radar/custom_tracks` and `/radar/occupancy_grid` alongside `/radar/tracks` in Foxglove `.mcap` files.

---

# PART 2: Future Roadmap — Cross-Modal Auto-Labeler, Radar-Only ML & Onboard V&V

> [!NOTE]
> **Deferred Scope:** Part 2 begins *after* Part 1 (Phases 1–3) is complete and verified. Preserved here so the full architectural vision and design guardrails remain intact.

### Phase 4: Cross-Modal Auto-Labeler, Radar-Only ML Training Pipeline & Onboard Tracker V&V

Leverages `tools/radar_perception_core/` + `tools/vision/` to turn every recorded RoadSense drive into a high-precision ML dataset and automated onboard-tracker testbench.

#### [NEW] `tools/radar_autolabeler/`
1. **`cross_modal_labeler.py` (Offline Non-Causal Teacher):**
   - Runs `radar_perception_core` (point grouping, multipath tagging, static grid, ego-motion) + `tools/vision/` (2D `bbox_2d` frustums, semantic class `car/truck/bus/motorcycle/person`, 3D orientation).
   - Performs **non-causal forward-backward RTS smoothing** across track lifespans to bridge 1–3 frame radar/vision dropouts cleanly.
   - Assigns **per-point semantic & instance ground truth** to every raw radar point:
     - `semantic_class`: `0=STATIC_BG_CLUTTER`, `1=CAR`, `2=TRUCK_BUS`, `3=TWO_WHEELER`, `4=PEDESTRIAN`, `5=STATIC_OBSTACLE`, `6=GUARDRAIL`, `7=MULTIPATH_GHOST`, **`-1=IGNORE_OUT_OF_CAM_FOV`** (never label out-of-camera-FOV points as background!)
     - `instance_id`: globally consistent object track ID
     - `label_confidence`: continuous `[0..1]` score (highest when 2D camera frustum + radar Doppler cluster + temporal track all agree)
     - `ego_comp_stack`: ego-motion-warped $T$-frame sliding point cloud (`[x, y, z, vr_world, snr, rcs_cal, dt_ms]`, default $T = 5$ frames = $250\text{ ms}$).
2. **`dataset_exporter.py`:**
   - Exports versioned, **session-disjoint** (never frame-leaking) datasets in **Parquet / NPZ** + **Foxglove MCAP label-inspection overlays** for visual QA.
   - Maintains a **Human-Verified Golden Test Split** (edge cases + Tests 1–6) strictly held out from training so the ML student is validated independently of Vision edge-case errors.
3. **`radar_ml/` (Radar-Only Point-Cloud Detector — Student Model):**
   - Lightweight PyTorch (using existing `cv313` CUDA env) multi-frame radar point-cloud segmentation + object proposal network (PointNet++ / Pillar-Radar / Radar-Point-Transformer) predicting per-point semantic class + center offset vector + objectness.
   - Trained strictly on radar-only input features using confidence-weighted focal/cross-entropy loss ignoring `-1` out-of-FOV points.
4. **`onboard_vnv_bench.py` (Low-Spec Onboard Tracker V&V Suite):**
   - Uses the **Vision+Tracker Teacher** (and later the **Trained Radar ML Model**) as the automated reference oracle to score AWR1843 onboard TLV 3 tracks across hours of recordings: Precision, Recall, MOTA/MOTP, ID-switch rate, Range/Velocity MAE, Stationary Recall, and Clutter False-Alarm Rate per driving hour (FA/hr).

---

## Verification Plan

### Phase 1 Verification (Immediate Next Execution)
- **Automated Tests:**
  ```powershell
  conda run -n roadsense-mcap pytest tools/radar_characterization/tests/ -v
  ```
  Verifies `radar_frames.bin` decoding parity with `RadarTlvDecoder.kt`, 2D camera-frustum radar projection math, synthetic Z-variance/standstill-jitter/antenna-rolloff recovery, and `radar_sensor_profile.json` schema integrity.
- **Test 0 Real-Data Run (Immediate Day-0 Run):**
  ```powershell
  conda run -n roadsense-mcap python tools/radar_characterization/run_characterization.py --fleet logs/ --vision-dir tools/vision/output/json/
  ```
  Generates the Day-0 Radar Behavior Report, **Class × Range signature plots** (`truck` far vs. `motorcycle/person` near vs. clutter), and baseline `radar_sensor_profile.json`.
- **Manual Field Tests (Tests 1–6):** User collects targeted clips per `RADAR_CHARACTERIZATION_TEST_PROTOCOL.md`; re-run `run_characterization.py` to lock final calibrated parameters.

### Phase 2 Verification (Standalone Tracker KPI Gates)
- `conda run -n roadsense-mcap pytest tools/radar_perception_core/tests/ -v`
- **Head-to-Head Replay Benchmark Gates (vs. Onboard TLV 3 using Vision Oracle + Foxglove Dual-Tracker MCAP):**
  - Stationary object recall (standstill & moving) $\ge 90\%$ within 50 m.
  - $\ge 80\%$ reduction in confirmed false-positive tracks on foliage, signboards, and multipath.
  - $\ge 50\%$ reduction in ID switches & far-field ($>35\text{ m}$) track drops.

### Phase 3 Verification (Android Real-Time Kotlin Engine)
- `$env:JAVA_HOME = "C:\Users\rakadu1.AHEAD\Android_Studio\android-studio-quail4-windows\android-studio\jbr"; ./gradlew testDebugUnitTest`
- Python-vs-Kotlin numerical parity tests on real frame fixtures + 1,000-frame dense benchmark verifying `< 3.5 ms` P95 and zero steady-state GC.
- Manual on-device verification: `0` UART sequence drops (`Bug #29`) and live `DUAL_OVERLAY` comparison in BEV & AR Viewfinder.

### Phase 4 Verification (Part 2 Future — Auto-Labeler, Radar ML & Onboard V&V)
- Visual QA of exported per-point labels in Foxglove MCAP across diverse drives.
- Session-disjoint train/val/Golden-test evaluation of the Radar-Only ML detector (mIoU on per-point segmentation + 3D/BEV mAP).
- Automated V&V scorecard comparing Onboard TLV 3 vs. Custom Physics Tracker vs. Radar-Only ML Student on the held-out Golden Set.
