# Plan #132: Phase 2 — Standalone Dual-Path Radar Perception Core & Head-to-Head Replay Benchmark

> **Document ID:** `132` | **Parent Roadmap:** [`130_plan_radar_characterization_and_custom_perception_tracker.md`](130_plan_radar_characterization_and_custom_perception_tracker.md)  
> **Builds Directly On:** [`131_walkthrough_phase1_radar_pointcloud_characterization.md`](131_walkthrough_phase1_radar_pointcloud_characterization.md) & `reports/phase1_day0_baseline/radar_sensor_profile.json`  
> **Subsystem:** `07_PERCEPTION_AND_VALIDATION` | **Phase:** `Phase 2 of 3 (Part 1: Near-Term Real-Time Perception)`  
> **Completion Artifact:** Upon execution and verification, results will be documented in `132_walkthrough_phase2_standalone_dual_path_radar_tracker.md`.

---

## Goal Description

Phase 1 characterized **501,583 real AWR1843BOOST frames** (34 sessions / ~7 hours of driving, 9 Vision-matched drives) and proved quantitatively why the onboard TLV 3 tracker fails (`0.054` stationary tracks/frame at standstill, `42.5%` short-lived track churn, `46.9% → 23.6%` recall collapse with range, and `77.55%` in-FOV false positives).

**Phase 2 builds and proves the replacement perception engine offline on PC (`tools/radar_perception_core/`):**
1. **Clean, Standalone, UI-Agnostic Python Package (`tools/radar_perception_core/`):** Pure NumPy + scalar linear algebra (zero SciPy / scikit-learn / black-box dependencies) engineered **1:1 for zero-GC Kotlin porting in Phase 3**, while exposing **per-point ownership** (`point -> track_id, motion_class, multipath_flag, clutter_hint`) and **ego-motion deltas** so Part 2's future Auto-Labeler & Radar ML pipeline plugs in cleanly.
2. **Directly Calibrated to Our 6 Phase 1 Empirical Discoveries:**
   - **Empirical Range- & Azimuth-Normalized Excess SNR** (instead of textbook `+40 log10(R)`, which Phase 1 proved over-inflates 60 m points by ~30 dB because AWR1843 `snr_db` drops only `-3.1 dB/decade`!).
   - **Zero Raw Z in Clustering:** Drops `z` completely from DBSCAN (eliminating the `20.5%` general / `28.3%` far-field Z-shattering bug) and uses inverse-variance weighted Z *only* inside `< 12 m` for overhead gantry/signboard filtering.
   - **Standstill Doppler Bin Guard + Sub-Centimeter Range Lock:** Uses the measured `0.55–0.65 m/s` standstill Doppler floor + multi-frame spatial displacement consistency (exploiting AWR1843's `0.002 m` range precision!) so ±1 Doppler bin jitter never spawns phantom moving tracks.
   - **GTRACK 1-Point Retention for Sparse Far Targets:** Because median cars beyond 15 m return only `2.0` points (and VRUs beyond 30 m return `1.0` point), existing tracks grab points directly via polar Mahalanobis gating before clustering—eliminating `minPts = 3` dropouts!
   - **World-Locked Static Occupancy Grid:** Replaces CV-filtered stationary tracks with a scrolling $120 \times 160$ (`0.5 m` cell) Log-Odds occupancy grid + per-cell clutter classifier (`FOLIAGE`, `OVERHEAD_SIGN`, `GUARDRAIL`, `STATIC_OBSTACLE`) + Connected-Components static object extraction.
   - **Non-Destructive Geometric Multipath Tagger:** Replaces onboard's destructive 2 m Y-row filter (which deleted `33.3%` of same-row real Vision pairs!) with physics-checked sidelobe (`ΔSNR ≥ 10–13 dB`), double-bounce (`2R, 2v_r`), trailing-wake, and mirror-wall tags.
3. **Head-to-Head Replay Benchmark & Foxglove Dual-Tracker MCAP Injector:** Replays real Vision-matched RoadSense drives through both **Custom Tracker** and **Onboard TLV 3**, scoring them on identical KPIs against Vision ground truth and generating a **Dual-Tracker Foxglove `.mcap`** (`/radar/tracks` onboard vs. `/radar/custom_tracks` + `/radar/custom_occupancy_grid` + `/radar/custom_point_ownership` + `/camera/video`) for frame-by-frame visual sign-off before Phase 3 Android porting.

---

## User Review Required

> [!IMPORTANT]
> **Key Phase 2 Architectural Decisions Locked From Phase 1 Data**
> 1. **Excess SNR Replaces Raw `+40 log10(R)` RCS:**
>    Because Phase 1 measured a boresight SNR slope of **`-3.1 dB/decade`** (TI's Range CFAR already normalizes out most $1/R^4$ decay), every point will compute **empirical range- & azimuth-compensated Excess SNR**:
>    $$\text{SNR}_{\text{excess}} = \text{SNR}_{\text{dB}} - \left(\text{SNR}_{\text{ref}} + s_R \log_{10}(\max(R, 1.0)) + 2 G_{\text{LUT}}(\theta)\right)$$
>    where $s_R \approx -3.1\text{ dB/dec}$ and $2 G_{\text{LUT}}(\theta)$ comes directly from `radar_sensor_profile.json`. This keeps clutter vs. vehicle thresholding flat from `5 m` to `80 m`!
> 2. **Kotlin-Portability Discipline (Zero-GC Mirroring):**
>    All Phase 2 algorithms will avoid SciPy/pandas/dynamic graph libraries—using fixed-size structures, explicit 6×6 matrix ops, 2D flat-array grid indexing, and pure NumPy/Python loops whose logic maps 1:1 to pre-allocated Kotlin `FloatArray`s in Phase 3 (`Plan #133`).
> 3. **Dual-Path ID Namespace:**
>    - Dynamic tracks use IDs `1..9999` (`is_stationary = False`).
>    - World-anchored Static Objects extracted from the Occupancy Grid use IDs `10001..19999` (`is_stationary = True`) so downstream consumers (BEV, AR Viewfinder, Radar-Vision Fusion, and Auto-Labeler) can instantly distinguish them while sharing one unified `TrackState` schema.
> 4. **Zero Modifications to Existing Production Scripts:**
>    All Phase 2 code lives strictly inside `tools/radar_perception_core/`. Existing `logs/` and `tools/vision/output/mcap/*_with_vision.mcap` remain strictly read-only; Dual-Tracker Foxglove MCAPs are written as new files into `reports/phase2_benchmarks/`.

---

## Detailed Dual-Path Pipeline Architecture

```mermaid
flowchart TD
    IN["Raw TLV 1 Points (x, y, z, vr, snr) + Optional CAN TLV5 + Phone 200Hz IMU"] --> EGO

    subgraph S0["Stage 0: ego_motion.py"]
        EGO["Tiered Ego-Motion: Tier1 CAN -> Tier2 IMU Gyro + Doppler RANSAC -> Tier3 Pure RANSAC"]
        ZUPT["Grade-Safe ZUPT Standstill Lock (CAN / Gyro Variance / Median |vr|)"]
        EGO --> ZUPT
    end

    PROF["radar_sensor_profile.json (Phase 1 Calibrated LUTs & Curves)"] --> PREP

    subgraph S1["Stage 1: physics_preprocessor.py"]
        PREP["Polar (R, theta), Empirical Noise (sigma_R, sigma_th, sigma_vr), Z-Trust w_z(R), Excess SNR"]
        WVR["World-Compensated Radial Velocity v_world_r (with mount lever-arm)"]
        MP["Geometric Multipath Tagger (Sidelobe dSNR>=10dB, Double-Bounce 2R/2vr, Wake, Mirror-Wall)"]
        MOT["Motion Partition: STATIC | DYNAMIC | JITTER_AMBIGUOUS"]
        PREP --> WVR --> MP --> MOT
    end

    ZUPT --> PREP

    MOT -->|"STATIC (and non-multipath)"| GRID
    MOT -->|"DYNAMIC (and non-multipath)"| ALLOC

    subgraph S2A["Stage 2A: occupancy_grid.py (Static Environment)"]
        GRID["Scrolling 2D Log-Odds Grid (120x160 @ 0.5m, X:-30..30m, Y:0..80m) Warped by Ego Delta"]
        STATS["Per-Cell Running Stats: log_odds, excess_snr mean/var, weighted Z (<12m), micro-Doppler RMS"]
        CLUT["Semantic Cell Classifier: FOLIAGE | OVERHEAD_SIGN | GUARDRAIL | STATIC_OBSTACLE"]
        CCL["8-Connected CCL -> World-Anchored Static Objects (IDs 10001+) + Guardrail Lines"]
        GRID --> STATS --> CLUT --> CCL
    end

    CCL -.->|"Guardrail X Lines"| MP
    CCL -.->|"Cross-Cell Motion Promotion (Zero-Doppler Crossing VRU)"| ALLOC

    subgraph S2B["Stage 2B: gtrack_dynamic_tracker.py + polar_dbscan.py (Dynamic Road Users)"]
        ALLOC["1. GTRACK Point-to-Track Polar Mahalanobis Allocation (1-pt far-field retention!)"]
        UPD["2. SNR-Weighted Group Measurement + 2-Model IMM-EKF (CV + CA, 6D State, Joseph Update)"]
        EXIST["3. Bayesian Log-Odds Existence + Multi-Frame Displacement Guard (Kills Jitter Ghosts)"]
        PDB["4. Polar 2D Range-Adaptive DBSCAN (R, theta, v_world_r; NO raw Z) on Unallocated Points"]
        SPAWN["5. Tentative Track Birth + Motion-Aligned Extent (L, W, yaw)"]
        ALLOC -->|"Allocated Pts"| UPD --> EXIST
        ALLOC -->|"Unallocated Pts"| PDB --> SPAWN
    end

    CCL --> OUT["PerceptionFrameResult (Dynamic Tracks + Static Objects + Occupancy Grid + Per-Point Ownership + Ego Delta)"]
    EXIST --> OUT
    SPAWN --> OUT
```

---

## Proposed Changes

### Standalone Package: `tools/radar_perception_core/`

#### [NEW] [__init__.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/__init__.py)
Exports the public standalone API (`RadarPerceptionEngine`, `RadarSensorProfile`, `EgoHint`, `PerceptionFrameResult`, `TrackOutput`, `PointAnnotation`, `OccupancyGridSnapshot`).

---

#### [NEW] [types.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/types.py)
Clean, immutable dataclasses defining the single-source interface contract (shared by replay benchmarks, Phase 3 Kotlin port, and Part 2 Auto-Labeler):
- `EgoHint`: optional `(can_valid, can_speed_mps, can_yaw_rate_radps, phone_yaw_rate_radps, phone_gyro_norm_radps, gnss_speed_mps)`.
- `EgoState`: `(vx_right_mps, vy_fwd_mps, yaw_rate_radps, is_standstill, source_tier, delta_x_m, delta_y_m, delta_yaw_rad, ransac_inlier_ratio)`.
- `PointAnnotations` (SoA NumPy arrays of length `N`, 1:1 with input TLV 1 points):
  - `range_m`, `azimuth_rad`, `world_vr_mps`, `excess_snr_db`, `z_trust_weight`
  - `motion_class` (`0=STATIC, 1=DYNAMIC, 2=JITTER_AMBIGUOUS`)
  - `multipath_flag` (`0=NONE, 1=SIDELOBE, 2=DOUBLE_BOUNCE, 3=WAKE, 4=MIRROR_WALL`)
  - `assigned_track_id` (`-1` if clutter/noise, `1..9999` dynamic, `10001+` static obstacle)
  - `clutter_hint` (`0=OBJECT, 1=FOLIAGE, 2=OVERHEAD_SIGN, 3=GUARDRAIL, 4=MULTIPATH, 5=NOISE`)
- `TrackOutput`: `(tid, x, y, vx, vy, ax, ay, major_size, minor_size, orientation_deg, state, is_stationary, existence_prob, confidence_pct, num_points, excess_snr_mean, class_hint, point_indices)`.
- `OccupancyGridSnapshot`: compact `uint8` class map + `float32` occupancy probability grid (`120 × 160`) + detected left/right guardrail lateral positions.
- `PerceptionFrameResult`: combines `frame_number`, `mono_ns`, `ego_state`, `point_annotations`, `tracks` (dynamic + static unified), `occupancy_grid`, and `proc_time_ms`.

---

#### [NEW] [profile.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/profile.py)
- Loads and validates `radar_sensor_profile.json` (defaulting cleanly to `reports/phase1_day0_baseline/radar_sensor_profile.json` or embedded empirical Phase 1 defaults).
- Provides fast O(1) helper methods:
  - `lookup_two_way_gain_db(azimuth_deg)` (linear interpolation over the 25-point $5^\circ$ LUT)
  - `compute_excess_snr_db(snr_db, range_m, azimuth_deg)` using empirical `snr_ref + slope * log10(R) + 2*G(theta)`
  - `compute_z_trust_weight(range_m)`: $w_z(R) = \exp(-(R / R_{z,\max})^2)$ (`0.0` beyond `15 m`)
  - `polar_measurement_variances(range_m, azimuth_rad, excess_snr_db)` returning $(\sigma_R^2, \sigma_\theta^2, \sigma_{v_r}^2)$

---

#### [NEW] [ego_motion.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/ego_motion.py)
- **Tier 1 (CAN + Gyro):** Uses signed TLV 5 `can_speed_mps` + `can_yaw_rate_radps` (or Phone 200 Hz IMU gyro with calibrated sign if CAN IMU is stuck).
- **Tier 2 (Phone 200 Hz IMU + Pure-Radar Doppler RANSAC):** Runs vectorized 2-point Doppler RANSAC with lateral Tikhonov regularization (proven `0.221 m/s` P50 in Phase 1!) smoothed with a lightweight 1D α-β / IIR filter + Phone IMU yaw rate (with standstill bias auto-zeroing).
- **Tier 3 (Pure Radar-Only):** Doppler RANSAC `(vx, vy)` with straight-ahead yaw fallback.
- **Grade-Safe ZUPT Standstill Lock:** Hysteresis state machine (`enter` when speed `< 0.15 m/s` & gyro `< 0.04 rad/s` for 3 frames; `exit` when speed `> 0.30 m/s` or gyro `> 0.08 rad/s`). When locked, outputs exact `delta_x = 0, delta_y = 0, delta_yaw = 0` so the Static Occupancy Grid has **strictly zero drift at traffic lights / parked tests**.

---

#### [NEW] [physics_preprocessor.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/physics_preprocessor.py)
- Computes polar coordinates $(R, \theta)$, `excess_snr_db`, `z_trust_weight`, and lever-arm compensated world radial velocity:
  $$v_{\text{world},r} = v_r + (v_{\text{ego},x} - \omega_z y_{\text{mount}})\sin\theta + (v_{\text{ego},y} + \omega_z x_{\text{mount}})\cos\theta$$
- **Adaptive Motion Classification:**
  - At **Standstill (ZUPT locked):** Uses Phase 1's empirical `static_doppler_floor = 0.55–0.65 m/s` (absorbing the ±1 Doppler FFT bin jitter!) so `|v_world_r| <= 0.60` → `STATIC`, `> 0.60` → `DYNAMIC` (subject to spatial displacement verification in `gtrack_dynamic_tracker.py`).
  - While **Moving:** Uses speed- and azimuth-adaptive residual gate $\tau_v(\theta) = \max(0.65, 0.50 + 0.08 |v_{\text{ego}}| |\sin\theta|)$ to absorb azimuth-coupling error on roadside static walls during turns!
- **Non-Destructive Geometric Multipath Tagger** (replaces broken `detectAndFilterReflections.py`):
  1. **Azimuth Sidelobe:** Flags weaker point `j` *only* if stronger point `i` has `|R_i - R_j| < 0.8 m`, `|vr_i - vr_j| < 0.35 m/s`, `|az_i - az_j| > 8°`, **AND** `snr_i - snr_j >= 10.5 dB`! (Equal-strength real vehicles at the same range are NEVER deleted!)
  2. **Double-Bounce:** Flags weaker point `j` at `|R_j - 2*R_i| < 1.5 m`, `|vr_j - 2*vr_i| < 0.6 m/s`, `|az_i - az_j| < 6°`, `snr_i - snr_j >= 5.0 dB`.
  3. **Trailing Wake:** Flags low-excess-SNR point `j` directly behind a strong close target (`R_j - R_i ∈ [1.0, 6.5] m`, `|az_i - az_j| < 3.5°`, `|vr_i - vr_j| < 0.5 m/s`, `snr_i - snr_j >= 8.0 dB`).
  4. **Mirror-Wall Ghost:** Uses extracted guardrail lateral positions `(left_wall_x, right_wall_x)` from the previous frame's Occupancy Grid to flag weaker dynamic points mirrored outside a solid barrier (`x_ghost ≈ 2*x_wall - x_true`, matching `y` & `vr` within tolerance).

---

#### [NEW] [occupancy_grid.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/occupancy_grid.py)
- **Scrolling 2D Evidential Occupancy Grid (`120 × 160` cells @ `0.5 m`, covering `X ∈ [-30, +30] m, Y ∈ [0, +80] m`):**
  - Stored as flat contiguous `float32` / `uint8` arrays (`19,200` elements) so Kotlin Phase 3 mirrors the exact memory layout!
  - **Ego-Motion Warp:** On each moving frame (`|delta_y| > 0` or `|delta_yaw| > 0`), warps previous grid cells into the new sensor frame via inverse rigid transform `(cos dψ, sin dψ, dx, dy)` with bilinear interpolation on `log_odds` and nearest-neighbor on running metadata (skipped completely during ZUPT standstill for **zero diffusion & zero CPU cost**!).
  - **Inverse Sensor Model Update (Static Points):**
    - Hit cell: `log_odds += L_hit(excess_snr)` (clamped `[-3.0, +8.0]`), updates EMA `excess_snr_mean`, `excess_snr_var`, inverse-variance weighted `z_mean` (`z_w_sum += w_z(R)`), `micro_doppler_rms`, and `hit_count`.
    - Free-space ray carving: lightweight Bresenham ray up to `R - 1.5 m` gently decrements `log_odds -= L_free` (`0.18`) to clear stale ghost cells when an obstacle moves away!
    - Gentle temporal decay (`0.96×` per frame when unobserved) clears transient single-frame speckles cleanly.
- **Per-Cell Semantic Clutter Classifier:**
  - `OVERHEAD_SIGN`: `z_w_sum >= 1.5` (meaning observed inside reliable `< 12 m` Z range!) AND `z_weighted_mean > 2.3 m` → suppressed from obstacle tracks.
  - `FOLIAGE`: low `excess_snr_mean` + high temporal `excess_snr_var` + elevated `micro_doppler_rms` + low spatial coherence → suppressed.
  - `GUARDRAIL`: long collinear static ridge (`length >= 6.0 m`, `width <= 1.5 m`) along left/right road corridor (`|x| ∈ [2.0, 10.0] m`) → feeds `left_wall_x` / `right_wall_x` back to Stage 1's mirror-wall multipath tagger!
  - `STATIC_OBSTACLE`: confirmed occupied cells (`log_odds >= 2.2`, `hit_count >= 3`, non-foliage, non-overhead, non-guardrail) → grouped via fast 8-connected Connected-Components Labeling (CCL).
- **World-Anchored Static Object Tracking & Cross-Cell Promotion:**
  - Associates extracted CCL components to previous static objects (after ego-warping previous centroids!) via nearest world-frame centroid distance (`≤ 1.8 m`) to maintain rock-solid persistent IDs (`10001+`).
  - **Static-to-Dynamic Promotion Hook:** If a compact static object's world-compensated centroid displaces monotonically by `> 1.2 m` over 6–10 frames (e.g., a pedestrian/cyclist crossing perpendicularly at $90^\circ$ with near-zero Doppler!), it emits a promotion candidate directly into Stage 2B's dynamic tracker!

---

#### [NEW] [polar_dbscan.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/polar_dbscan.py)
- Strictly **2D Polar + Doppler** (`R, θ, v_world_r`) — **never touches raw `z`**!
- Elliptical range-adaptive neighborhood gate:
  $$\left(\frac{\Delta R}{\epsilon_R}\right)^2 + \left(\frac{\Delta\theta}{\epsilon_\theta(R)}\right)^2 + \left(\frac{\Delta v_{\text{world},r}}{\epsilon_v}\right)^2 \le 1$$
  with $\epsilon_R = 2.0\text{ m}$, $\epsilon_\theta(R) = \max(4.5^\circ, \text{atan}(2.2 / R))$, $\epsilon_v = 1.2\text{ m/s}$, and `min_pts = 2` (grounded in Phase 1's discovery that median cars beyond 15 m return only `2.0` points!).
- Zero `80`-point raw-SNR truncation cap (processes all unallocated dynamic points so signboards never starve real vehicles).

---

#### [NEW] [gtrack_dynamic_tracker.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/gtrack_dynamic_tracker.py)
- **Fixed Slot Pool (`MAX_DYNAMIC_TRACKS = 64`):**
  1. **Ego-Compensated Prediction (`2-Model IMM-EKF`: `CV` + `CA`, 6D State `[px, py, vx, vy, ax, ay]`):**
     - Transforms track position & velocity into the new sensor frame using exact ego odometry `(-delta_x, -delta_y, -delta_yaw)` BEFORE propagating target kinematics, then runs 2-model CV + CA mixing & prediction (cleanly conditioned, zero `omega` Jacobian singularities!).
  2. **GTRACK Direct Point-to-Track Allocation (Solves Far-Field Sparsity & Split/Merge):**
     - For every dynamic (non-multipath) point, computes polar measurement innovation `(ΔR, Δθ, Δvr)` and Mahalanobis distance $d_M^2$ against each active track's predicted polar measurement + track extent spread.
     - Assigns each point to its best gated track (Confirmed tracks get priority over Tentative tracks; hard physical bounds `|ΔR| ≤ 3.5 m`, `|Δvr| ≤ 2.5 m/s` prevent cross-stealing).
     - **Even 1 single point** at `50–80 m` keeps an existing confirmed track locked without coasting or dropping!
  3. **SNR-Weighted Group Measurement + Joseph Polar EKF Update:**
     - Computes linear-SNR-weighted group centroid `(R_c, θ_c, vr_c)` of all allocated points, adapts measurement noise $R_{\text{eff}} = R_{\text{sensor}} / \sqrt{N_{\text{pts}}} + \alpha \Sigma_{\text{spread}}$, and updates both CV and CA models via **Joseph-form covariance update** (unconditionally PSD!).
  4. **Bayesian Log-Odds Track Existence (IPDA-Style) & Displacement Consistency Guard:**
     - Maintains continuous log-odds existence $L_k$ (`P_exist = sigmoid(L_k)`): increases on hit weighted by polar likelihood + `excess_snr_db`, decays smoothly on miss.
     - **Standstill / Jitter Displacement Guard:** Tracks cumulative net world-frame displacement $\Delta s_{\text{world}}$ since birth. A tentative "dynamic" track that stays stationary in world coordinates ($\Delta s_{\text{world}} < 0.6\text{ m}$ after 5 frames) is **blocked from confirming** as a dynamic vehicle—killing jittering leaves and phantom ±1-bin reflections dead!
     - Confirmation threshold: `P_exist >= 0.78` and `hits >= 3` and displacement guard passed; Coasting up to `10` frames (`0.5 s` — 2× onboard!) before deletion when `P_exist < 0.15`.
  5. **Unallocated Point Birth:** Remaining unallocated dynamic points enter `polar_dbscan.py` (with proximity suppression against existing tracks) to spawn new Tentative tracks.
  6. **Motion-Aligned Extent Estimation:** Exponentially smooths `(major_size, minor_size)` from allocated point spread projected onto the track's velocity heading (eliminating wild PCA orientation flips on 2-point clusters!).

---

#### [NEW] [engine.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/engine.py)
Clean `RadarPerceptionEngine(profile)` facade orchestrating Stages `0 → 1 → 2A → 2B` per frame, exposing `process_frame(points, dt_s, ego_hint, frame_number, mono_ns) -> PerceptionFrameResult` and `reset()`.

---

#### [NEW] [replay_benchmark.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/replay_benchmark.py)
Head-to-head quantitative benchmark & Foxglove Dual-Tracker MCAP exporter:
1. **Head-to-Head KPI Scorecard (Custom vs. Onboard TLV 3 on Real Vision-Matched Drives):**
   Replays real RoadSense drives (e.g., `session_20261209_172815`, `session_20261124_120846`, `session_20261117_165808`, `session_20261120_112453`) and computes side-by-side:
   - Standstill stationary object presence (`tracks/frame` at standstill)
   - Vision Recall by range bin (`0–20 m`, `20–40 m`, `40–70 m`) — overall, moving, and stationary!
   - In-FOV Unmatched False Positive Rate (%) & False Alarms per minute
   - Track Churn (`% tracks lasting < 10 frames`) & Median Track Lifespan
   - Range / Lateral MAE vs. Vision ground truth (within 35 m reliable Vision zone)
   - Python per-frame CPU latency (`P50 / P95 ms`)
2. **Non-Destructive Foxglove Dual-Tracker MCAP Exporter (`--export-mcap`):**
   Copies an existing `*_with_vision.mcap` (preserving `/camera/video`, `/vision/geo_tracks`, `/radar/points`, onboard `/radar/tracks`, `/tf`, and all attachments byte-for-byte!) and chronologically injects 3 new Foxglove channels:
   - `/radar/custom_tracks` (`foxglove.SceneUpdate` — cyan dynamic cuboids + amber static obstacle cuboids + velocity arrows + class/existence labels)
   - `/radar/custom_occupancy_grid` (`foxglove.Grid` — 2D world-locked occupancy & clutter class heatmap!)
   - `/radar/custom_point_ownership` (`foxglove.PointCloud` — raw points colored by `assigned_track_id` / `motion_class` / `multipath_flag`!)

---

#### [NEW] [test_perception_core.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tests/test_perception_core.py)
Comprehensive automated `unittest` suite covering:
1. **Profile & Excess SNR:** Verifies 25-point LUT interpolation, `-3.1 dB/dec` flat excess SNR across `10–70 m`, and Z-trust decay (`~1.0` at 5 m → `~0.0` at 30 m).
2. **Ego-Motion & ZUPT:** Tests Tier 1 CAN, Tier 2 IMU+RANSAC (`< 0.25 m/s` error), Tier 3 Pure Radar, and zero-drift ZUPT lock/unlock hysteresis.
3. **Geometric Multipath Rejection:** Proves two equal-strength cars in the same 2 m Y-row are **both preserved** (fixing onboard bug!), while a `-14 dB` sidelobe ghost, `2R/2v_r` double-bounce ghost, and mirror-wall ghost are accurately tagged!
4. **Static Occupancy Grid & Clutter Classification:** Tests standstill stationary car stability (0 drift over 40 frames), moving ego-warp tracking of a parked car, overhead gantry suppression (`z > 2.3 m` at `10 m`), windy foliage suppression (low excess SNR + high SNR var + micro-Doppler), and zero-Doppler crossing target promotion!
5. **GTRACK Dynamic Tracker & 1-Point Retention:** Tests a far-field car dropping from 4 points → **1 point** for 15 frames and asserting continuous track ID with 0 drops; tests two closely passing cars (no merge!); tests standstill ±1-bin Doppler jitter (blocked by displacement guard — 0 phantom tracks!).
6. **End-to-End Engine & Benchmark Smoke Test:** Runs `RadarPerceptionEngine` on synthetic multi-object scene asserting valid `PerceptionFrameResult` contract and per-point ownership consistency.

---

## Verification Plan

### Automated Unit & Scenario Tests
```powershell
conda run -n roadsense-mcap python -m unittest discover -s tools/radar_perception_core/tests -v
```
All synthetic physics, clutter rejection, standstill stability, 1-point retention, and multipath unit tests must pass (`0` failures).

### Real-World Head-to-Head Replay Benchmark (Custom vs. Onboard TLV 3)
```powershell
conda run -n roadsense-mcap python tools/radar_perception_core/replay_benchmark.py `
    --session logs/session_20261209_172815 `
    --vision-json tools/vision/output/json/session_20261209_172815_vision_tracks.json `
    --source-mcap tools/vision/output/mcap/session_20261209_172815_with_vision.mcap `
    --profile reports/phase1_day0_baseline/radar_sensor_profile.json `
    --export-mcap reports/phase2_benchmarks/session_20261209_172815_dual_tracker.mcap
```
Plus multi-session sweep across `session_20261117_165808`, `session_20261124_120846`, and `session_20261209_172815`.

### Phase 2 Exit KPI Gates (Must Beat Onboard TLV 3 Decisively Before Phase 3 Kotlin Port)
| KPI Metric | Onboard TLV 3 Baseline (Phase 1 Measured) | Phase 2 Custom Target Gate |
| :--- | :---: | :---: |
| **Standstill Stationary Tracks/Frame** | `0.054` (95% dead) | **Rock-solid stable detection** of parked obstacles in view |
| **Vision Recall (`0–20 m` / `20–40 m` / `40–70 m`)** | `46.9% / 30.2% / 23.6%` | **Significant improvement across all 3 range bins** (especially `20–70 m` via 1-pt GTRACK retention!) |
| **In-FOV Unmatched False Positive Rate** | `77.55%` | **Major reduction (`≥ 50–70%` relative FP drop)** via excess-SNR + foliage/overhead/multipath filtering |
| **Short-Lived Track Churn (`< 10` frames)** | `42.5%` | **`< 15%`** (3× cleaner track stability) |
| **Visual Inspection in Foxglove Studio** | Baseline `/radar/tracks` | User visually signs off on `dual_tracker.mcap` comparing `/radar/custom_tracks` + `/radar/custom_occupancy_grid` vs. `/radar/tracks` + camera video |

### Manual Verification
Open `reports/phase2_benchmarks/session_20261209_172815_dual_tracker.mcap` in **Foxglove Studio** and inspect standstill stops, parked vehicles, roadside foliage/signboards, guardrails, and distant moving vehicles side-by-side against onboard `/radar/tracks` and synced `/camera/video`. Once satisfied, we document results in `132_walkthrough_phase2_standalone_dual_path_radar_tracker.md` and draft **Plan #133 (Phase 3: Real-Time Zero-GC Kotlin Port in RoadSense)**.
