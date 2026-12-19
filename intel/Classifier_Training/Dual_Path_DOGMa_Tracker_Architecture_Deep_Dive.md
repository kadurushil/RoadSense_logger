# RoadSense Dual-Path Radar Perception & DOGMa Architecture — Technical Study Guide

> **Document Purpose:** End-to-end technical reference explaining how the RoadSense custom radar tracker works, how static and dynamic objects are separated using the Dynamic Occupancy Grid Map (DOGMa) + GTRACK IMM-EKF dual-path architecture, and how `TrackPromotionGate` turns raw radar detections into an ADAS-ready perception contract.  
> **Navigation Hub:** [`00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md`](00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md)  
> **Codebase Scope:**  
> - **Python Reference:** `tools/radar_perception_core/`  
> - **Shared C++17 Core:** `app/src/main/cpp/radar_perception_core/`  
> - **Android JNI & Live GL BEV:** `app/src/main/java/com/bajajauto/roadsense/perception/` & `ui/components/gl/`  
> **Last Updated:** 2026-12-18  

---

## 1. High-Level Philosophy: Why Dual-Path + DOGMa?

A single classic tracker (such as TI's onboard GTRACK) struggles in cluttered urban driving for three fundamental reasons:
1. **Multipath & Elevation Artifacts:** Roadside walls, guardrails, and tree foliage produce ghosts, double-bounce reflections, and $\pm 15.18\text{ m/s}$ BPM Doppler-aliased spikes.
2. **Stationary vs. Moving Ambiguity:** A parked car, light pole, or brick wall has zero world velocity, yet slight ego-speed lag (e.g., CAN IIR filtering) or Doppler bin quantization ($\approx 0.474\text{ m/s}$) makes stationary points look like they are moving—spawning phantom dynamic tracks.
3. **Extended Objects vs. Point Clusters:** A 15-meter compound wall or L-shaped building corner cannot be modeled cleanly as a single point-target EKF state; it needs a **spatial grid**.

RoadSense solves this by splitting perception into **two complementary estimators** that arbitrate each other every 20 Hz frame (`50 ms`), unified into a single non-overlapping object list:

```mermaid
flowchart LR
    IN["Raw TI TLV 1 Point Cloud\n(xr, yr, zr, vr, snr_db) @ 20 Hz"] --> S0["Stage 0: EgoMotionEstimator\n(4-Tier Kinematics + ZUPT Lock)"]
    S0 --> S1["Stage 1: PointPhysicsPreprocessor\n(z_sign=-1, Excess SNR, world_vr, Multipath Tags)"]

    S1 -->|"Static + Ambiguous Points\n+ Dynamic OBB Carve-Out"| S2A["Stage 2A: StaticOccupancyGrid (DOGMa)\n120x160 @ 0.5m Bilinear Ego-Warped Grid"]
    S2A --> S2A2["Stage 2A-2: SceneStructureAnalyzer\n6-Class PCA Separation + Road Corridor"]
    S2A2 -->|"Remaining Obstacle Mask"| S2A3["Stage 2A-3: Static Track Extraction\n(World-Anchored S10001+)"]

    S1 -->|"Dynamic + Unassigned Points\n+ Static Prior + Zone Prior"| S2B["Stage 2B: GtrackDynamicTracker\nPolar DBSCAN + 6D IMM-EKF (D1..9999)"]
    S2A2 -->|"Zone & Structure Dominance Veto"| S2B
    S2A3 -->|"Cross-Cell Crossing Promotions"| S2B

    S2A3 --> S2D["Stage 2D: TrackPromotionGate\n1:1 Consolidation, Wall Veto, Pole/Barrier Promo"]
    S2B -->|"Part A: Dynamic OBB Exclusion"| S2D
    S2A2 --> S2D

    S2D --> OUT1["/radar/custom_tracks\n(ADAS-Ready: VEHICLE, VRU, PARKED_VEHICLE,\nSTATIC_HAZARD, POLE, WALL_BARRIER)"]
    S2D --> S2C["Stage 2C: Drivable Free-Space Corridor\n(drivable_length_m, x_left/right_free)"]
    S2C --> OUT2["/radar/road_corridor"]
```

---

## 2. Coordinate Frames & Conventions

Every internal calculation uses **Canonical Radar ISO** coordinates:
- $+X$: **Right** (meters)
- $+Y$: **Forward** (meters, $0\dots 80\text{ m}$)
- $+Z$: **Up** (meters above radar mount)
- $\psi$ (Yaw): **CCW-positive** around $+Z$

> **Important Hardware Quirk (`z_sign = -1.0`):**  
> TI's `MRR_3TX_BPM_HWA` DSP outputs an inverted elevation sign ($-\sin\theta_{\text{el}}$), making above-ground targets appear at negative $Z$. Stage 1 immediately multiplies raw $z$ by `profile.z_sign = -1.0` (`zr_up = -zr`), restoring true upward-positive $Z$.

When exporting to Foxglove Studio (`radar_link`), coordinates convert to **ROS FLU**:
$$X_{\text{FLU}} = Y_{\text{ISO}}, \quad Y_{\text{FLU}} = -X_{\text{ISO}}, \quad Z_{\text{FLU}} = Z_{\text{ISO}}$$

---

## 3. Stage 0: Ego-Motion Estimation (`EgoMotionEstimator`)

*Files:* `ego_motion.py` | `ego/ego_motion.cpp` & `ego/doppler_ransac.cpp`

To separate a stationary wall from a moving car, the tracker must first know **how the radar itself is moving** (`vx_right_mps`, `vy_fwd_mps`, `yaw_rate_radps`) and the exact frame-to-frame displacement (`delta_x_m`, `delta_y_m`, `delta_yaw_rad`).

### 3.1 Four-Tier Kinematic Priority
1. **Tier 0 — Direct VCU Wheel Speed + CAN / Phone Gyro:**
   - Uses direct VCU wheel speed (`/can/VCU_Vehicle_Info3.ETS_VCU_trueWheel_Speed_kph` or `Info1`), bypassing the radar board's IIR-lagged CAN echo.
   - Because wheel speed is unsigned (positive in reverse), Radar Doppler RANSAC resolves forward vs. reverse sign (`vy_r < -0.45 m/s` with `inlier_ratio >= 0.45`).
   - Fuses with Doppler RANSAC (`0.55 * vy_r + 0.45 * ext_spd` when consistent within `1.5 m/s`) and includes a **CAN stuck-value watchdog**.
2. **Tier 1 — Phone 200 Hz IMU Yaw + Radar RANSAC:**
   - Used when CAN yaw is unavailable or frozen (`can_imu_stuck`); converts landscape phone gyro (`phone_yaw_sign = -1.0`) and continuously estimates gyro bias during standstill.
3. **Tier 2 — Pure Radar Doppler RANSAC:**
   - Estimates $(v_x, v_y)$ from the consensus of static background points via deterministic RANSAC:
     $$v_r(\theta_i) = -(v_x \sin\theta_i + v_y \cos\theta_i)$$
4. **Tier 3 — Grade-Safe ZUPT Standstill Lock:**
   - Prevents stationary grid drift at traffic lights or on a bench:
     - **With CAN:** Enters standstill when `|v| < 0.14 m/s` and `gyro < 0.06 rad/s` for 3 frames; unlocks immediately at `|v| > 0.28 m/s` (~1.0 km/h) or `gyro > 0.10 rad/s`.
     - **Without CAN (Bench / Pure Radar):** Holds `zupt_hold` when `imu_still` (`gyro < 0.06 rad/s`), `zero_vr_cnt >= 4` (`|vr| <= 0.50 m/s`), and GNSS `< 0.35 m/s`; unlocks only when `spd_mag > 0.45 m/s`, `med_abs_vr > 0.45 m/s`, or `gyro > 0.09 rad/s`.

---

## 4. Stage 1: Physics Preprocessor & Multipath Tagger

*Files:* `physics_preprocessor.py` | `physics/physics_preprocessor.cpp` & `physics/multipath_tagger.cpp`

For every raw radar point $i \in \{0\dots N-1\}$:

1. **Range-CFAR & Azimuth-Gain Normalized `excess_snr_db`:**
   $$\text{SNR}_{\text{expected}}(R, \theta) = \text{cfar\_snr\_ref} + \text{slope} \cdot \log_{10}\!\left(\frac{\max(R, 1)}{10}\right) + G_{\text{2way}}(\theta)$$
   $$\text{excess\_snr\_db}_i = \text{snr\_db}_i - \text{SNR}_{\text{expected}}(R_i, \theta_i)$$
   - `cfar_snr_ref = 21.8 dB`, `slope = -3.1 dB/decade`, and `G_2way(theta)` is a 25-point empirical LUT from `-60°` to `+60°`.
   - Positive `excess_snr_db` indicates strong metallic reflectors (vehicles, poles); negative values indicate diffuse clutter (foliage, curbs).

2. **Elevation Trust Weight (`z_trust_weight`):**
   $$w_z(R) = \exp\!\left(-\left(\frac{R}{R_{\max}}\right)^2\right), \quad R_{\max} = 12.0\text{ m}$$
   AWR1843 elevation accuracy degrades quadratically with range; `z_trust_weight` ensures overhead gantry classification only trusts $Z$ inside reliable short/mid range (`z_w_sum >= 1.2`).

3. **Ego-Compensated Radial Velocity (`world_vr_mps`):**
   $$v_{r,\text{ego\_pred}}(\theta_i) = -(v_{x,\text{ego}} \sin\theta_i + v_{y,\text{ego}} \cos\theta_i)$$
   $$v_{r,\text{world},i} = v_{r,i} - v_{r,\text{ego\_pred}}(\theta_i)$$
   A genuinely stationary object has $v_{r,\text{world}} \approx 0\text{ m/s}$ regardless of ego speed.

4. **Non-Destructive Multipath Tagger (6 Geometric Artifacts):**
   Tags points without deleting them (keeping raw points auditable):
   - `SIDELOBE`: Within $\Delta r \le 0.80\text{ m}$, $\Delta v_r \le 0.40\text{ m/s}$, $\Delta\theta \ge 8^\circ$, and $\Delta\text{SNR} \ge 10.5\text{ dB}$ below a bright reflector.
   - `DOUBLE_BOUNCE`: Behind a primary target by $\Delta r \approx 1.5\text{ m}$ with matching Doppler.
   - `WAKE`: Behind a moving vehicle (`1.0–6.5 m`, $\Delta\theta \le 3.5^\circ$, $\Delta\text{SNR} \ge 8.0\text{ dB}$).
   - `MIRROR_WALL`: Symmetric ghost reflected across a confirmed guardrail/wall line.
   - `BPM_GHOST`: Velocity near the unambiguous folding boundary ($\pm 15.18\text{ m/s}$).
   - `PARALLEL_WALL_BOUNCE`: Multi-bounce reflection along a continuous wall.

5. **Point `motion_class` Assignment:**
   Using adaptive Doppler floor `static_doppler_floor_mps = 0.62 m/s` and `moving_world_vr_static_gate_mps = 0.80 m/s`:
   - `MOTION_STATIC`: $|v_{r,\text{world}}|$ within the static gate (or sitting on a mature static DOGMa prior with low residual velocity).
   - `MOTION_DYNAMIC`: Clearly exceeds the adaptive velocity gate and is not a multipath ghost.
   - `MOTION_JITTER_AMBIGUOUS`: Borderline velocity or multipath-tagged point; routed safely to DOGMa rather than birthing noisy dynamic tracks.

---

## 5. Stage 2A: Static Occupancy Grid (DOGMa)

*Files:* `occupancy_grid.py` | `grid/occupancy_grid.cpp`

### 5.1 Grid Geometry & Bilinear Ego-Warping
- **Dimensions:** $N_X = 120$ ($X \in [-30, +30]\text{ m}$) $\times$ $N_Y = 160$ ($Y \in [0, 80]\text{ m}$), cell size $= 0.5\text{ m}$ ($19,200$ cells total).
- **Per-Cell State Arrays (SoA):**
  - `log_odds` $\in [-3.0, +8.0]$: Bayesian occupancy evidence ($p_{\text{occ}} = \sigma(\text{log\_odds}) = \frac{1}{1 + e^{-\text{log\_odds}}}$).
  - `hits` $\in [0, 50]$: Cumulative static-frame hit count.
  - `snr_mean`, `snr_var`: Exponentially smoothed excess SNR and frame-to-frame SNR variance (speckle).
  - `micro_dop_sq`: Exponentially smoothed $v_{r,\text{world}}^2$ (captures fluttering leaves/foliage).
  - `z_w_sum`, `z_val_sum`: Trust-weighted elevation accumulator.

- **Ego-Warping Every Frame:**
  When `ego.is_standstill == False`, the previous grid is transformed into the new sensor frame by inverse rigid motion $(-\Delta x, -\Delta y, -\Delta\psi)$ using **bilinear interpolation** on `log_odds`, `hits`, `snr_mean`, `snr_var`, `micro_dop_sq`, `z_w_sum`, and `z_val_sum`, with gentle temporal decay so old unobserved cells fade cleanly.
  > *Note on Low-Speed Visual Appearance:* At low speeds ($< 20\text{ km/h}$), $\Delta y \approx 0.07\text{–}0.20\text{ m/frame}$ is smaller than half a cell ($0.25\text{ m}$), so repeated bilinear interpolation causes slight sub-cell diffusion ("tails") behind peaks, whereas above $20\text{ km/h}$ each frame shifts by $\ge 0.6\text{ cells}$.

### 5.2 Dynamic-First Carve-Out + Evidence Accumulation
1. **Dynamic OBB Carve-Out:** Before updating DOGMa, predicted footprints of confirmed genuinely moving `D*` tracks (`wspd >= 1.50 m/s`, or `>= 0.65 m/s` for compact VRUs) suppress static accumulation inside their boxes so braking/slowing cars never smear into the static map.
2. **Free-Space Ray Carving:** For static points at $R \ge 4.0\text{ m}$, 6 samples along the ray from ego up to $R - 1.5\text{ m}$ subtract `-0.14` from `log_odds`, carving out open drivable road.
3. **Hit Accumulation:** Each in-grid `STATIC`/`AMBIGUOUS` point adds:
   $$\Delta L = \text{clip}(1.45 + 0.14 \cdot \text{excess\_snr\_db},\; 0.75,\; 2.8)$$
   to `log_odds` and `+1.0` to `hits`.

### 5.3 Semantic Cell Classification
Cells with **`log_odds >= 2.0` (`occ_prob >= 0.88`) AND `hits >= 2.2`** are active (`occ_mask`) and classified:
1. **`CLUTTER_OVERHEAD_SIGN` (`2`):** `z_w_sum >= 1.2` and `z_mean >= 3.85 m` (highway gantries/bridges—excluded from ground obstacles).
2. **`CLUTTER_FOLIAGE` (`1`):** Low excess SNR (`<= -2.5 dB`) with high speckle (`snr_var >= 7.0 dB^2`) or micro-Doppler, OR moderate SNR (`<= 3.5 dB`) with *both* high speckle and high micro-Doppler.
3. **`CLUTTER_OBJECT` (`0`):** Remaining solid static cells (`obstacle_cand_mask`).

---

## 6. Stage 2A-2 & 2C: `SceneStructureAnalyzer` & Drivable Free-Space Corridor

*Files:* `road_corridor.py` | `scene/structure_classifier.cpp` & `scene/road_corridor.cpp`

`SceneStructureAnalyzer` groups `obstacle_cand_mask` + `foliage_mask` via multi-scale Connected Component Labeling (CCL) and 2×2 PCA into **6 mutually exclusive structural classes**:

| Label | Detection Criteria | Downstream Action |
| :--- | :--- | :--- |
| **`BUILDING`** (`0`) | Large/deep mass (`area >= 4.0 m^2`, `l_min >= 2.2 m`) or corner absorption with `behind_free_frac <= 0.25` | Carves corridor boundary; suppressed from `S*` unless encroaching `<= 2.2 m` |
| **`WALL`** (`1`) | Elongated continuous outer barrier (`eig_ratio`, span, persistence) | Carves corridor boundary; suppressed from `S*` unless blocking path `<= 2.2 m` |
| **`FOLIAGE_CURB`** (`5`) | Outer-corridor (`|d_lat| > 2.3 m`) porous/low-hit (`hits <= 3.1`, `snr <= 4.5 dB`) clusters (`span_y >= 2.5 m` or `>= 6` cells) | Carves boundary; **100% suppressed** from `S*` and `/radar/custom_tracks` |
| **`POLE_EXEMPT`** (`4`) | Compact (`<= 1.0 m`), high-contrast (`+2.8 dB` above wall neighbors), range-adaptive SNR peak (`>= 6.8/7.5 dB`, `snr_var < 45`) | Rescued from `wall_mask`; promoted to `/radar/custom_tracks` if `<= 3.5 m` |
| **`HARD_GUARD`** (`2`) | Remaining obstacle inside the **Hard Inner Safety Gate (`min_d_center <= 2.2 m`)** | **Protected collision hazard** — never suppressed |
| **`ROAD_OBJECT`** (`3`) | Remaining obstacle outside `2.2 m` | Kept if in `ZONE_DRIVABLE_ROAD` or shoulder |

### Zone Grid & Stage 2C Drivable Free-Space Corridor
- **`zone_grid`:** Every $(y, x)$ cell is labeled:
  - `ZONE_DRIVABLE_ROAD` (`0`): Inside the curvature-predicted road corridor.
  - `ZONE_ROAD_BOUNDARY` (`1`): On a confirmed `WALL`, `BUILDING`, or `FOLIAGE_CURB` edge.
  - `ZONE_BEYOND_STRUCTURE` (`2`): Strictly *behind* a confirmed solid `WALL`/`BUILDING` ray-by-ray (stops behind-wall ghost clutter while leaving side-alleys/intersections open).
- **Stage 2C (`compute_drivable_freespace`):** Uses independent left/right EMA-smoothed widths clamped to `[2.2 m, 10.0 m]` and scans forward along the curved path against both `D*` and `S*` tracks to compute exact `drivable_length_m` and `blocked_by` (`OPEN | DYNAMIC | STATIC | WALL | SQUEEZE`).

---

## 7. Stage 2A-3: Static Track Extraction (`S10001+`)

*Files:* `occupancy_grid.py` | `grid/occupancy_grid.cpp`

Over the remaining `obstacle_cand_mask` cells (after `WALL`, `BUILDING`, `FOLIAGE_CURB` are removed):
1. Runs gap-bridging CCL (`dy = ±2`, `dx = ±1` cells) to group adjacent hits into `ObsDetection` clusters.
2. **In-Path vs. Outer Energy Gate:**
   - **In-path (`min_d_c <= 2.2 m`):** Requires `max_lo >= 2.0` (`occ_prob >= 0.88`) and preserves even `1`-cell low-SNR targets (critical for standstill behind small bikes/cars).
   - **Outer (`min_d_c > 2.2 m`):** Requires `max_lo >= 2.6`, rejects `ZONE_BEYOND_STRUCTURE` and `|d_lat| > 7.5 m`, suppresses weak 1–2 cell `ZONE_ROAD_BOUNDARY` specks, and drops 1-cell specks with `excess_snr < -1.5 dB`.
3. Associates detections with ego-warped `_StaticTrackSlot`s (`tid >= 10001`, radius `2.25 m`). Emits `CONFIRMED` once `hits >= 4` (and coasts up to 4 missed frames if mature).
4. **Cross-Cell Motion Promotion (`static_promotions`):** If a compact (`< 3.0 m`) in-road `S*` track walks laterally across cells (`|disp_x| >= 0.85 m`, `|vx| >= 0.70 m/s`) at low ego speed (`<= 3.5 m/s`)—i.e., a zero-Doppler perpendicular crossing pedestrian—it hands off to `GtrackDynamicTracker` and clears its static cells.

---

## 8. Stage 2B: Dynamic IMM-EKF Tracker (`GtrackDynamicTracker`)

*Files:* `gtrack_dynamic_tracker.py` | `tracking/gtrack_manager.cpp`, `imm_ekf.cpp`, `polar_dbscan.cpp`

1. **Predict & Allocate (GTRACK):** Predicts all active `D*` slots with a **6D 2-Model Interacting Multiple Model EKF (IMM-EKF)** blending Constant Velocity (`CV`) and Constant Acceleration (`CA`), then gates `DYNAMIC`/`AMBIGUOUS` points using Mahalanobis distance.
2. **Polar 2D DBSCAN:** Clusters unassigned dynamic points in $(R, \theta, v_r)$ space (`eps_r`, `eps_az`, `eps_vr`) to birth new `TENTATIVE` dynamic tracks.
3. **Bayesian Existence & Physical Displacement Guard:**
   Every `TENTATIVE` track is hidden from `/radar/custom_tracks` until it proves genuine physical motion:
   - `p_exist = sigmoid(log_odds_exist) >= 0.74`
   - `max_world_disp_m >= 0.60 m` (`>= 1.80 m` if on `ZONE_ROAD_BOUNDARY`)
   - `dop_consistent`: world displacement rate matches Doppler speed (`disp_rate >= 0.24 * min(world_spd, 16.0)` or `max_world_disp >= 1.8 m`)
   - `hits >= 4` (`3` if clean in-road non-sidelobe with `disp >= 1.0 m`; `6` for sidelobe/rate-error; **`8` if on `ZONE_ROAD_BOUNDARY`**).
4. **Stage 6B — DOGMa Static Dominance Pruner:**
   Even if a `D*` track births before DOGMa matures, once DOGMa confirms a `WALL`, `BUILDING`, `FOLIAGE_CURB`, or `POLE` (`ov == 2`) at that footprint, any ambiguous `D*` with `w_spd < 2.2 m/s`, `(hits <= 6 and w_spd < 5.5 m/s)`, `is_promoted_crossing`, or `(age >= 6 and disp < 1.5 m)` is immediately pruned.
5. **Part A — Cross-Path OBB Mutual Exclusion:**
   Confirmed moving `D*` tracks (`wspd >= 1.50 m/s`, or `>= 0.65 m/s` for compact VRUs) suppress any overlapping `S*` track or `ROAD_OBJECT`/`HARD_GUARD` structure inside their oriented bounding box.

---

## 9. Stage 2D: `TrackPromotionGate` (Perception Sensor Contract)

*Files:* `track_promoter.py` | `scene/track_promoter.cpp`

Stage 2D is the final arbiter that transforms raw `D*`, `S*`, and `SceneStructure` outputs into a **100% clutter-free, non-overlapping `/radar/custom_tracks` object list** for downstream ADAS controllers (FCW, AEB, BSD):

1. **DOGMa Wall/Building/Foliage Veto on `S*`:** Drops any `S*` track overlapping confirmed `FOLIAGE_CURB` or non-blocking `WALL`/`BUILDING` (`min_d_center > 2.2 m`).
2. **1-to-1 `SceneStructure` Consolidation:** Merges multiple fragmented `S*` tracks inside the same `HARD_GUARD` or `ROAD_OBJECT` into **one** single track (keeping the most mature `tid` and adopting the full structure dimensions).
3. **Strict Semantic Classification:**
   - `VEHICLE` (`1`) / `VRU` (`2`): From `GtrackDynamicTracker` (`D1..9999`).
   - `PARKED_VEHICLE` (`4`): `S*` static track with `2.8 m <= maj <= 9.5 m`, `min >= 1.2 m`, `area >= 3.5 m^2`, and `excess_snr_mean >= 3.0 dB`.
   - `STATIC_HAZARD` (`5`): Other confirmed in-road/shoulder static obstacles.
   - `POLE` (`6`): Matched `S*` + `POLE_EXEMPT`, or persistently tracked `POLE_EXEMPT` (`<= 3.5 m` from centerline, `hits >= 4` $\rightarrow$ `P20001+`).
   - `WALL_BARRIER` (`7`): Persistently tracked `WALL` or `BUILDING` **only when path-blocking or closely encroaching (`min_d_center <= 2.2 m`)** with `hits >= 4` $\rightarrow$ `W20001+`. Ordinary parallel roadside walls stay in `/radar/road_corridor`.
4. **Output Enrichment & Hygiene:**
   - Computes median `z` (from points with `z_trust >= 0.35`), `semantic_source` (`DYNAMIC_EKF | DOGMA_STATIC | SCENE_PROMOTED`), `class_confidence_pct`, and curved-path `adas_zone` (`IN_PATH <= 1.8 m`, `ADJACENT_LANE <= 4.2 m`, `OUTER_CONTEXT > 4.2 m`).
   - Emits **only `CONFIRMED` & `COASTED`** objects (`state in {3, 4}`), with strict zero-overlap OBB deduplication across all classes.

---

## 10. Dual-Backend Parity & Real-Time Execution

- **PC (`radar_perception.dll`) & Android (`libradar_perception.so`):** Both compile from the exact same zero-heap-allocation C++17 codebase (`~0.245 ms/frame` on PC, **>16× faster** than Python), verified by `test_native_parity.py`.
- **Android Live Cockpit (`RadarPerceptionNative.kt` + `BevGlVertexPacker.kt`):** Runs on a background worker at 20 Hz without touching raw `radar_frames.bin`, rendering semantic class boxes/colors in OpenGL ES 3.0 (2D & 3D) alongside toggleable `DOGMa` cells and outlined `Struct ON` footprints.
