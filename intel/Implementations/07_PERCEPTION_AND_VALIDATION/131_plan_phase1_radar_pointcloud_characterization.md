# Plan #131: Phase 1 — AWR1843 Point-Cloud Characterization & Vision-Guided Radar Profiling

> **Document ID:** `131` | **Parent Roadmap:** [`130_plan_radar_characterization_and_custom_perception_tracker.md`](130_plan_radar_characterization_and_custom_perception_tracker.md)  
> **Subsystem:** `07_PERCEPTION_AND_VALIDATION` | **Phase:** `Phase 1 of 3 (Part 1: Near-Term Real-Time Perception)`  
> **Completion Artifact:** Upon execution and verification, results will be documented in `131_walkthrough_phase1_radar_pointcloud_characterization.md`.

---

## Goal Description

Before designing or tuning any custom tracking algorithm, we need empirical, quantitative ground truth on how our specific **TI AWR1843BOOST (Custom MRR 3.125 Mbps)** DSP sees the physical world. Guessing DBSCAN radii, Z-height cutoffs, Doppler thresholds, or RCS gates leads to the same brittle heuristics found in the onboard tracker.

**Phase 1 delivers three concrete outputs:**
1. **Automated PC Characterization Suite (`tools/radar_characterization/`):** A Python analysis toolkit that runs offline on the PC over both existing recorded drives (`logs/session_*` + `tools/vision/output/`) and newly collected controlled test clips—requiring **zero changes to the Android app** during Phase 1.
2. **Vision-Guided Day-0 Radar Profile (Test 0):** Automated cross-modal characterization joining existing synced Vision tracks (`bbox_2d`, `class_name`, `dimensions_3d`, `position_3d`) with raw TLV 1 radar point clouds to quantify how **object class & size look across range** (e.g., `truck` at 55 m vs. `motorcycle/person` at 10 m vs. in-FOV clutter/foliage/signboards) and to audit onboard TLV 3 failure modes.
3. **Controlled 6-Test Field Protocol (`RADAR_CHARACTERIZATION_TEST_PROTOCOL.md`) & Calibrated Sensor Profile (`radar_sensor_profile.json`):** A concise field recording runbook for controlled scenarios (standstill distance ladder, azimuth sweep, clutter zoo, multipath) plus a compact, firmware-bound JSON calibration file (~3 KB of parametric curves & 1D lookup tables) that directly configures both the Phase 2 Python tracker and the Phase 3 Android Kotlin tracker.

---

## Operational Workflow: Phone vs. PC Division of Labor

```mermaid
flowchart LR
    subgraph PHONE["Android Phone (RoadSense App - Unchanged in Phase 1)"]
        REC["Record Normal Drives or Short 20-30s Controlled Clips (Tests 1-6)"]
        SYNC["Existing ADB Sync / Web Dashboard Pull to PC"]
        REC --> SYNC
    end

    subgraph PC["PC Python Toolkit (tools/radar_characterization/ - Fully Automated)"]
        T0["Test 0: Existing logs/ (11 drives) + tools/vision/output/ (8+ Vision JSON/MCAPs)"]
        T16["Tests 1-6: Newly Synced Controlled Clips"]
        READ["session_reader.py (TLV 1-7 + IMU + GNSS + Vision JSON/MCAP)"]
        PROJ["vision_radar_profiler.py (Exact SpatialProjectionEngine 2D Frustum Matching)"]
        ANA["analyzers.py (7 Physics Analyzers: Z-Trust, Jitter, RCS/Gain, Clutter, Multipath, Ego, TLV3 Audit)"]
        PROF["profile_builder.py -> radar_sensor_profile.json (~3 KB Curves + 1D LUTs)"]
        REP["report_generator.py -> PNG Plots + Radar Behavior Report (.md / .html)"]

        T0 --> READ
        T16 --> READ
        SYNC --> T16
        READ --> PROJ
        READ --> ANA
        PROJ --> ANA
        ANA --> PROF
        ANA --> REP
    end

    PROF -->|"Loaded in Phase 2 (Python) & Phase 3 (Android Kotlin)"| NEXT["Next Phases: Custom Tracker (Plan #132 & #133)"]
```

---

## How Characterized Knowledge Is Stored & Used in the App (`radar_sensor_profile.json`)

The app will **not** store raw logs or heavy databases. Phase 1 distills millions of radar points into a single **~3 KB JSON profile** (`radar_sensor_profile.json`, bundled as compiled defaults and overridable from `/sdcard/Android/data/com.bajajauto.roadsense/files/calibration/radar_sensor_profile.json`) consisting of three lightweight representations:

1. **Parametric Physics Equations (O(1) arithmetic per point):**
   - **Z-Trust Curve:** $\sigma_z(R) = \sigma_{z0} + k_z R$, giving weight $w_z(R) = \exp(-(R / R_{z,\text{max}})^2)$ so far-field Z noise automatically decays to zero weight.
   - **Polar Noise Model:** $\sigma_R$, $\sigma_\theta(\theta, \text{SNR}) = \sigma_{\theta,0} / \cos^2(\theta)$, and standstill Doppler ceiling $v_{r,\text{static,99.5\%}}$.
2. **Compact 1D Lookup Tables (LUTs — 10 to 25 floats each, linear interpolation):**
   - **Antenna Gain Roll-Off LUT:** $2 G_{\text{dB}}(\theta)$ at $5^\circ$ azimuth steps across $[-60^\circ, +60^\circ]$ (`25 floats`) to calibrate $\text{RCS}_{\text{cal}} = \text{SNR} + 40\log_{10}(R) - 2G_{\text{dB}}(\theta)$.
   - **Range-Bin Empirical Class Priors LUT:** Expected `(num_points_p50, rcs_cal_p25/p50/p75, extent_m_p50, snr_std_p50)` across 4–6 range bins (`0–15, 15–30, 30–50, 50–80 m`) for `LARGE_VEHICLE`, `PASSENGER_CAR`, `VRU_2W`, `FOLIAGE`, and `SPECULAR_SIGN`—used as soft Bayesian likelihood weights (never brittle hard cutoffs!).
3. **Empirically Measured Gating Thresholds & TLV 7 Firmware Lock:**
   - Verified geometric multipath gates (`sidelobe_dr_m`, `sidelobe_min_dsnr_db`, `double_bounce_dr_m`, `wake_daz_deg`).
   - Bound to `tlv7_dss_version` / `tlv7_mss_version` so firmware/chirp changes trigger a warning if calibration drifts.

---

## User Review Required

> [!IMPORTANT]
> **Key Phase 1 Scope & Data Coverage**
> - **Immediate Data Available Right Now (Zero Fieldwork):**
>   - **11 raw sessions** in `logs/session_20261207_*`, `session_20261209_*`, and `session_20261210_125411` (all containing `radar_frames.bin`, `imu_frames.csv`, `gnss_fixes.csv`, `radar_camera_calib.json`).
>   - **8+ Vision-enriched MCAPs** in `tools/vision/output/mcap/*_with_vision.mcap` AND **11 Vision JSONs** in `tools/vision/output/json/*_vision_tracks.json` (including `session_20261209_172815` which has BOTH raw `radar_frames.bin` AND `*_vision_tracks.json`!).
> - Supporting **both** raw `radar_frames.bin` folders AND `*_with_vision.mcap` files in `session_reader.py` lets Test 0 mine **all 8+ historical Vision-matched drives immediately** on Day 0!
> - **Zero Android Code Changes in Phase 1:** RoadSense already records every raw sensor stream we need with GOLD-grade monotonic sync (`session_metadata.json`). Phase 1 stays strictly inside `tools/radar_characterization/` and `intel/RADAR_PROCESSING/`.

---

## Proposed Changes

### 1. Field Characterization Runbook (`intel/RADAR_PROCESSING/`)

#### [NEW] [RADAR_CHARACTERIZATION_TEST_PROTOCOL.md](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/RADAR_PROCESSING/RADAR_CHARACTERIZATION_TEST_PROTOCOL.md)
A concise, step-by-step operator runbook specifying:
- **Test 0 (Automated Day-0 Baseline):** Exact CLI commands and how to read the generated Class × Range signature charts and onboard TLV 3 audit.
- **Tests 1–6 (Controlled Field Protocol):** Exact physical layout, target placements, RoadSense recording duration (`20–30 s` per clip), session tag/bookmark naming convention (`char_t1_ladder_20m`, `char_t2_az_sweep`, `char_t3_foliage`, `char_t3_signboard`, `char_t3_gantry`, `char_t4_guardrail`, etc.), and a manifest JSON format so `run_characterization.py` ingests new test clips automatically.

---

### 2. Automated PC Characterization Package (`tools/radar_characterization/`)

#### [NEW] [__init__.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_characterization/__init__.py)
Package exports and shared dataclasses (`RadarFrameRecord`, `VisionTrack2D3D`, `AlignedSession`, `PointClassLabel`).

#### [NEW] [session_reader.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_characterization/session_reader.py)
Dual-mode high-speed loader supporting both RoadSense raw sessions and Vision-enriched MCAPs:
- **Raw Session Mode (`load_raw_session(session_dir, vision_json_path=None)`):**
  - Streams `radar/radar_frames.bin` (`ROAD` 24-byte big-endian header + 40-byte TI header + TLV 1–7, exact decoding parity with [RadarTlvDecoder.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/decoding/RadarTlvDecoder.kt)).
  - Loads `imu/imu_frames.csv`, `gnss/gnss_fixes.csv`, `radar_camera_calib.json`, `session_metadata.json`, and (if matched by session ID) `tools/vision/output/json/<session>_vision_tracks.json`.
  - Records exact TLV 1 `xyzQFormat` quantization step (`1 / 2^Q`) and TLV 7 firmware versions.
- **Vision-MCAP Mode (`load_vision_mcap(mcap_path, vision_json_path=None)`):**
  - Reads `/radar/points`, `/radar/tracks`, `/radar/diagnostics`, `/vehicle/telemetry`, `/imu/data`, `/camera/calib`, `/tf`, and `/vision/tracks` directly from `tools/vision/output/mcap/*_with_vision.mcap` (pairing with `*_vision_tracks.json` when available for exact `bbox_2d` pixels!).
- **Monotonic Sync Engine:** Aligns each 20 Hz radar frame to its nearest Vision frame (`|Δt| ≤ 40 ms`) and nearest 200 Hz IMU sample (`|Δt| ≤ 10 ms`) using `bisect` on `timestamp_mono_ns`.

#### [NEW] [projection.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_characterization/projection.py)
Exact 1:1 vectorized NumPy implementation of [SpatialProjectionEngine.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/fusion/engine/SpatialProjectionEngine.kt) (`R = R_roll * R_pitch * R_yaw`):
```python
def project_radar_points_to_image(
    x_radar: np.ndarray,
    y_radar: np.ndarray,
    target_height_m: float,
    calib: CameraCalib,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Projects radar (x_right, y_fwd) at assumed height above radar plane -> (u_px, v_px, valid_mask)."""
```
- Projects each radar point at **two vertical anchors** (`ground`: `z = -radarHeightM`, and `mid_body`: `z = 0.0 m`) so AWR1843's noisy raw `z` never causes a real vehicle point to miss its camera `bbox_2d`!
- Also computes camera HFOV mask (`is_in_reliable_camera_fov`: `u ∈ [margin, W - margin]` and `R ∈ [3.0, 75.0] m`) so peripheral radar points outside the camera's $\pm 35^\circ$ view are cleanly separated as `OUT_OF_CAM_FOV`.

#### [NEW] [vision_radar_profiler.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_characterization/vision_radar_profiler.py)
**Test 0 Automated Vision-Guided Radar Profiler:**
- **Step 1 — Point-to-Vision Dual-Domain Matching:**
  - Projects every TLV 1 point in each synced frame into camera pixels `(u_ground, v_ground)` and `(u_body, v_body)`.
  - Checks containment inside each Vision track's padded `bbox_2d` (10% horizontal padding for radar azimuth beamwidth, vertical span covering bottom contact to top of vehicle).
  - Applies a **range consistency gate** against Vision's `range_m` using quadratic monocular depth tolerance ($\Delta R_{\max}(R) = \max(3.5, 0.18 R + 0.004 R^2)$) so a close pedestrian in front of a distant truck doesn't steal the truck's points!
  - Resolves overlapping boxes by nearest range-to-Vision-track match.
- **Step 2 — Per-Object Radar Cluster Aggregation:**
  - For every Vision track instance `(frame, vision_track_id, class_name, range_m, dimensions_3d)` with $\ge 1$ matched radar point, computes:
    - `num_points`, `rcs_cal_mean`, `rcs_cal_max`, `snr_mean`, `snr_std`, `z_mean`, `z_std`, `z_iqr`, `extent_x_m`, `extent_y_m`, `doppler_mean`, `doppler_std`, `range_radar_mean`, `azimuth_deg`.
- **Step 3 — Stratified Class × Range Matrix ("Large Far vs. Small Near"):**
  - Aggregates percentiles (`P10, P25, P50, P75, P90`) across `(class_group × range_bin)`:
    - Classes: `truck_bus`, `car`, `two_wheeler`, `person`, `in_fov_unmatched_clutter`
    - Range bins: `0–15 m`, `15–30 m`, `30–50 m`, `50–80 m`
  - Explicitly compares **Vision-matched object points** vs. **in-FOV unmatched points** (foliage, signboards, guardrails, road bounce, multipath) on SNR, $\text{RCS}_{\text{cal}}$, Z distribution, and temporal persistence.
- **Step 4 — Optional Auto-Labeled Sample Export:** Saves compact `.npz` point tables (`x, y, z, vr, snr, rcs_cal, vision_class_id, vision_track_id, fov_flag`) for sanity checking and downstream reuse.

#### [NEW] [analyzers.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_characterization/analyzers.py)
Seven modular physics analyzers operating on `AlignedSession` streams:
1. **`analyze_z_trust_vs_range(sessions)`**:
   - Bins all points across `0–80 m` (5 m bins) and SNR quartiles; computes `z_std`, `z_iqr`, `|z| > 2.5 m` rate, and fits $\sigma_z(R) = \sigma_{z0} + k_z R$ + reliable Z-cutoff range $R_{z,\max}$.
   - **3D DBSCAN Shattering Audit:** Measures how often pairs of points belonging to the *same* Vision object (within 2.5 m in 2D XY and 1.0 m/s Doppler) fail onboard `myDBSCAN`'s 3D `dx² + dy² + dz² ≤ 9.0` check solely because of `dz²`!
2. **`analyze_standstill_jitter(sessions)`**:
   - Auto-detects standstill segments (`|v_can| < 0.15 m/s` or `gnss_speed < 0.25 m/s` + low IMU gyro/accel variance).
   - Tracks stationary reflections inside fine polar cells ($\Delta R = 0.5\text{ m}, \Delta\theta = 2^\circ$) across consecutive frames (`≥ 10` frames) to measure:
     - Empirical Doppler jitter: mean, std, P95, P99, P99.5 (`static_doppler_99p5_mps`)
     - Fraction of standstill points exceeding the onboard `0.05 m/s` threshold!
     - Empirical spatial jitter: $\sigma_R$, $\sigma_\theta$, $(\Delta x, \Delta y)$ frame-to-frame wobble.
3. **`analyze_rcs_and_antenna_pattern(sessions)`**:
   - Fits empirical two-way azimuth roll-off $2 G_{\text{dB}}(\theta)$ across $5^\circ$ azimuth bins (using both Test 2 dedicated sweeps when provided AND median static-background / matched-car SNR vs. azimuth on fleet drives).
   - Verifies $40\log_{10}(R)$ SNR decay slope vs. theoretical radar equation.
4. **`analyze_clutter_zoo(vision_results, clutter_manifest=None)`**:
   - Computes 10D feature distributions and Fisher/ROC separability scores between Vehicles, VRUs, In-FOV Unmatched Clutter, and (once collected) Test 3 labeled clips (`foliage`, `signboard`, `overhead_gantry`, `guardrail`, `parked_car`).
5. **`analyze_multipath_signatures(sessions)`**:
   - Scans frame point pairs for: (a) azimuth sidelobe candidates ($\Delta R < 1.0\text{ m}, \Delta v_r < 0.4\text{ m/s}$ vs. $\Delta\text{SNR}$), (b) double-bounce candidates ($R_2 \approx 2 R_1, v_2 \approx 2 v_1$), and (c) trailing wake candidates behind high-SNR close targets.
   - Quantifies how many **Vision-matched real objects** get erroneously deleted by onboard `detectAndFilterReflections.py`'s same-2m-Y-row rule!
6. **`analyze_ego_motion_and_residuals(sessions)`**:
   - Runs standalone Doppler RANSAC ego-speed estimator on raw TLV 1 points and benchmarks MAE/RMSE against TLV 5 VCU CAN speedometer; compares Phone 200 Hz IMU gyro yaw rate vs. TLV 5 CAN yaw rate.
   - Computes ego-compensated world radial velocity residual histogram $v_{\text{res}} = v_r + \mathbf{v}_{\text{ego}} \cdot \hat{\mathbf{u}}_r$ for Vision-static vs. Vision-moving targets.
7. **`audit_onboard_tlv3_failures(sessions, vision_results)`**:
   - Directly benchmarks onboard TLV 3 tracks against synced Vision tracks: stationary recall (standstill vs. moving), moving recall by range bin (`0–20, 20–40, 40–70 m`), far-field fragmentation/ID-churn rate, and unmatched false-positive rate inside camera FOV.

#### [NEW] [profile_builder.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_characterization/profile_builder.py)
Synthesizes analyzer outputs into the canonical **`radar_sensor_profile.json`** schema (with TLV 7 firmware metadata, parametric noise & Z-trust curves, $5^\circ$ antenna gain LUT, Class × Range empirical prior LUT, multipath gates, and provenance list of sessions used).

#### [NEW] [report_generator.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_characterization/report_generator.py)
Generates a self-contained characterization output bundle inside `reports/radar_char_<timestamp>/`:
- **6 High-Resolution Diagnostic PNG Charts:**
  1. `01_z_trust_and_3d_shatter.png` (Z scatter vs. range + empirical $\sigma_z(R)$ fit + 3D DBSCAN shatter rate)
  2. `02_standstill_jitter_profile.png` (Doppler & spatial jitter distributions at standstill vs. onboard 0.05 m/s threshold)
  3. `03_antenna_rolloff_and_rcs.png` (SNR vs. range $R^{-4}$ check + empirical azimuth roll-off LUT)
  4. `04_vision_class_x_range_matrix.png` (**Large Far vs. Small Near** heatmaps & boxplots for point count, $\text{RCS}_{\text{cal}}$, extent, Z-std across `truck/car/2W/person/clutter`)
  5. `05_multipath_and_row_collision.png` ($\Delta\text{SNR}$ vs. $\Delta R$ sidelobe/double-bounce distribution + onboard row-filter false deletion count)
  6. `06_ego_residuals_and_tlv3_audit.png` (RANSAC vs. CAN accuracy, world-$v_r$ residual separation, onboard TLV 3 recall/FP breakdown)
- **`radar_behavior_report.md` & `radar_behavior_report.html`:** Executive narrative summarizing every measured quirk, concrete parameter recommendations for Phase 2, and embedded charts.
- **`radar_sensor_profile.json`:** Ready-to-load calibration file.

#### [NEW] [run_characterization.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_characterization/run_characterization.py)
Single CLI entry point:
```powershell
# Day-0 Fleet + Vision-Guided Test 0 Sweep (Zero Fieldwork!)
conda run -n roadsense-mcap python tools/radar_characterization/run_characterization.py `
    --fleet logs/ `
    --vision-dir tools/vision/output/json/ `
    --mcap-dir tools/vision/output/mcap/

# Single Session Deep Dive
conda run -n roadsense-mcap python tools/radar_characterization/run_characterization.py `
    --session logs/session_20261209_172815 `
    --vision-json tools/vision/output/json/session_20261209_172815_vision_tracks.json

# Controlled Clutter Zoo / Field Tests (Tests 1-6)
conda run -n roadsense-mcap python tools/radar_characterization/run_characterization.py `
    --clutter-manifest tools/radar_characterization/clutter_manifest.json
```

#### [NEW] [test_characterization.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_characterization/tests/test_characterization.py)
Automated `pytest` suite verifying:
- Binary `radar_frames.bin` decoding parity against `RadarTlvDecoder.kt` (TLV 1–7 bit-exact fixtures).
- `projection.py` exact parity with `SpatialProjectionEngine.kt` on known `(x, y, z)` → `(u, v)` test vectors.
- Synthetic recovery tests: injects known $\sigma_z(R)$, standstill Doppler jitter $\sigma_{v_r}$, and antenna roll-off $2 G(\theta)$ into synthetic frames and asserts `analyzers.py` + `profile_builder.py` recover the exact ground-truth parameters within tight tolerances.
- Vision-radar dual-domain matching tests (overlapping boxes, range gating, out-of-FOV `IGNORE` masking).
- `radar_sensor_profile.json` schema validation.

---

## Verification Plan

### Automated Tests
```powershell
conda run -n roadsense-mcap pytest tools/radar_characterization/tests/ -v
```
All unit, projection-parity, and synthetic parameter-recovery tests must pass (`0` failures).

### Real-Data Day-0 Execution (Test 0 Fleet Sweep)
```powershell
conda run -n roadsense-mcap python tools/radar_characterization/run_characterization.py --fleet logs/ --vision-dir tools/vision/output/json/ --mcap-dir tools/vision/output/mcap/
```
Verify:
1. All 11 `logs/session_*` folders and Vision-matched drives parse with `0` crashes and report exact frame/point counts.
2. All 6 PNG charts, `radar_behavior_report.md`, and baseline `radar_sensor_profile.json` are generated cleanly.
3. Inspect the empirical **Class × Range signature matrix**, **Z-trust cutoff**, **standstill jitter floor**, and **onboard TLV 3 failure audit** together with the user.

### Manual Field Verification (Tests 1–6 — After Day-0 Review)
1. Using [RADAR_CHARACTERIZATION_TEST_PROTOCOL.md](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/RADAR_PROCESSING/RADAR_CHARACTERIZATION_TEST_PROTOCOL.md), record the targeted 20–30 s clips on the phone with RoadSense (specifically any gaps not covered by existing road drives, such as the Test 1 Distance Ladder, Test 2 Azimuth Sweep, and isolated Test 3 Foliage / Signboard / Overhead Gantry clips).
2. Sync to PC via existing RoadSense sync, re-run `run_characterization.py`, lock final `radar_sensor_profile.json`, and produce **`131_walkthrough_phase1_radar_pointcloud_characterization.md`** before creating **Plan #132 (Phase 2: Standalone Dual-Path Tracker)**.
