# RoadSense Custom Tracker & Scene Classifier — Handout & Parameter Reference Guide

> **Purpose:** Plain-English companion handout for the *Custom Tracker, DOGMa & Scene Classification* presentation. Explains how the classifiers actually work every 50 ms frame, where every file lives in the codebase, and what every parameter in `scene_structure_profile.json` and `radar_sensor_profile.json` means.  
> **Why This Document Exists (Instead of JSON Comments):** Standard JSON (RFC 8259) does **not** support `//` or `/* */` comments — adding comments breaks Python's `json.load()` and Android's `JSONObject`. Keeping both JSON files pure and documenting every field here keeps runtime parsers safe and clean.  
> **Last Updated:** 2026-12-23

---

## 1. The Big Picture: There Is No Black-Box Neural Network Here

A common point of confusion: **the `.tflite` models in `app/src/main/assets/models/` are strictly for the camera (YOLO26 / SSD Vision)** — NOT for the radar classifier.

Our radar scene classifier (Stage A) is a **physics-grounded, empirically calibrated rulebook** backed by **two JSON profiles**:

| JSON File | Plain-English Role | How It Was Created ("Trained") | File Location |
| :--- | :--- | :--- | :--- |
| **`radar_sensor_profile.json`** | Describes **how the AWR1843 hardware behaves** (noise floor, azimuth gain roll-off, elevation trust, multipath gates, vehicle size priors). | Automated statistical mining across **27 drives / 586,539 radar frames / 12 Vision MCAPs** (`tools/radar_characterization/`). | `app/src/main/assets/radar_sensor_profile.json` |
| **`scene_structure_profile.json`** | The **Scene Classifier Rulebook (`132c-v2`)**: 40 calibrated thresholds that carve static DOGMa blobs into 6 structural classes. | **Region-level Weak Supervision** from driver `EVENT → BRAKE` bookmarks (`calibrate_scene_priors.py`), verified on an **`11/11` pass/fail scorecard**. | `reports/phase2_benchmarks/scene_structure_profile.json` |

---

## 2. How Classification Actually Happens Every 50 ms Frame (4 Simple Steps)

1. **Cell-Level Quick Filter (Stage 2A — `occupancy_grid.py` / `.cpp`):**  
   Each occupied `0.5 m × 0.5 m` square checks height (`>= 3.85 m` → `OVERHEAD_SIGN`) and brightness flicker / leaf wiggle (`snr_var`, `micro_dop_sq` → `FOLIAGE`).
2. **Cluster & Shape Analysis (Stage 2A-2 — `structure_classifier.py` / `.cpp`):**  
   Connected solid squares are grouped together (CCL) and measured with 2×2 PCA (`length`, `width`, `area`, `elongation`, `angle to road`, `hits`, `SNR`, and `behind-wall ray shadow`).
3. **Rulebook Lookup (`scene_structure_profile.json`):**  
   Each cluster is tested against the calibrated thresholds in strict priority order:
   - Inside **`±2.2 m`** of the curved ego path? → **`HARD_GUARD`** *(protected collision hazard — never suppressed!)*
   - Deep/large mass (`area >= 8.5 m²`, `width >= 2.4 m`) or shadowed building corner (`behind_free_frac <= 0.25`)? → **`BUILDING`**
   - Long & thin barrier (`length >= 5.5 m`, `eig_ratio >= 4.5`)? → **`WALL`**
   - Compact bright metallic spike (`>= +2.8 dB` hotter than surrounding wall, `SNR >= 6.8/7.5 dB`)? → Rescued as **`POLE_EXEMPT`**
   - Outer curb, porous/patchy (`hits <= 3.1`, `SNR <= 4.5 dB`)? → **`FOLIAGE_CURB`** *(the `hits <= 3.1` cap is our **Asymmetric Safety Rule** so solid brick walls never get mislabeled as foliage)*
   - Anything else in road or shoulder → **`ROAD_OBJECT`**
4. **Final ADAS Promotion (Stage 2D — `track_promoter.py` / `.cpp`):**  
   Combines dynamic `D*` tracks + static `S*` tracks + scene structures, vetoes walls/foliage, consolidates duplicate boxes 1:1, and applies the metallic size gate (`2.8–9.5 m`, `SNR >= 3.0 dB`) to emit clean ADAS objects (`VEHICLE`, `VRU`, `PARKED_VEHICLE`, `STATIC_HAZARD`, `POLE`, `WALL_BARRIER`).

---

## 3. Where Every File Lives in the Codebase

| Layer | Purpose | Exact File Paths |
| :--- | :--- | :--- |
| **Offline Calibration & Training** | Mine sensor physics from raw drives + Vision MCAPs | `tools/radar_characterization/run_characterization.py`, `analyzers.py`, `vision_radar_profiler.py` |
| **Weak-Supervision Calibrator** | Replay `EVENT → BRAKE` scenarios, tune thresholds & score `11/11` | `tools/radar_perception_core/calibrate_scene_priors.py` |
| **Ground-Truth Manifest & Scorecard** | Spatial region boxes (`W1–W11`) & automated pass/fail metrics | `reports/phase2_benchmarks/scenario_manifest_20261216_165154.json`, `scene_classifier_scorecard.json` |
| **Active JSON Profiles** | Tuned rulebook & hardware physics profile | `reports/phase2_benchmarks/scene_structure_profile.json`, `app/src/main/assets/radar_sensor_profile.json` |
| **Python Reference Engine** | Loads JSON profiles and runs Stage 0 → 2D on PC | `tools/radar_perception_core/profile.py`, `tuning.py`, `scene/structure_classifier.py`, `scene/track_promoter.py` |
| **Shared C++17 Core** | Exact zero-heap `0.245 ms/fr` mirror (PC DLL + Android NDK) | `app/src/main/cpp/radar_perception_core/include/tuning_params.hpp`, `src/profile/sensor_profile.cpp`, `src/scene/structure_classifier.cpp`, `src/scene/track_promoter.cpp` |
| **Android Runtime Bridge** | Reads `assets/radar_sensor_profile.json` and calls C++ via JNI | `app/src/main/java/com/bajajauto/roadsense/perception/RadarSensorProfileLoader.kt`, `RadarPerceptionNative.kt` |

---

## 4. Parameter Reference: `scene_structure_profile.json` (`132c-v2`)

Every parameter in `reports/phase2_benchmarks/scene_structure_profile.json` explained in plain English:

### 4.1 Safety Shield & Road Corridor Geometry
| Parameter | Value | Plain-English Meaning |
| :--- | ---: | :--- |
| `hard_inner_gate_m` | `2.2` | Inner safety shield (`±2.2 m` around curved path). Anything inside is protected as `HARD_GUARD` and never suppressed. |
| `corridor_min_half_width_m` | `2.2` | Narrowest allowed half-width for the smoothed drivable road corridor. |
| `corridor_max_half_width_m` | `10.0` | Widest allowed half-width when no roadside walls are present. |
| `corridor_ema_alpha` | `0.2` | Smoothing weight (`20%` new, `80%` old) so corridor borders don't jitter frame-to-frame. |

### 4.2 `BUILDING` & Building-Corner Absorption
| Parameter | Value | Plain-English Meaning |
| :--- | ---: | :--- |
| `bldg_min_d_center_m` | `2.5` | Minimum lateral distance from ego path before a mass can be labeled `BUILDING`. |
| `bldg_min_l_min_m` | `2.4` | Minimum thickness (minor axis) required for a `BUILDING` facade. |
| `bldg_min_area_m2` | `8.5` | Minimum footprint area (`m²`) for a primary `BUILDING`. |
| `bldg_alt_l_maj_m` | `4.5` | Alternate rule: minimum length (`m`) for a compact deep building. |
| `bldg_alt_l_min_m` | `2.6` | Alternate rule: minimum thickness (`m`) paired with `bldg_alt_l_maj_m`. |
| `corner_min_d_center_m` | `3.8` | Minimum lateral distance to absorb oblique building-corner stubs into `BUILDING`. |
| `corner_min_hits` | `2.4` | Minimum hit persistence so transient objects aren't absorbed as building corners. |
| `corner_max_behind_free_frac` | `0.25` | Maximum open space allowed *behind* a corner (`<= 25%`); keeps open side alleys drivable. |
| `corner_neighbor_radius_m` | `3.5` | Search radius (`m`) to check if a corner stub sits next to an existing wall/building. |

### 4.3 `WALL` & Crossing-Pedestrian Wake Guard
| Parameter | Value | Plain-English Meaning |
| :--- | ---: | :--- |
| `wall_min_d_center_m` | `2.3` | Minimum lateral offset from path for parallel roadside `WALL` classification. |
| `wall_min_l_maj_m` | `5.5` | Minimum continuous length (`m`) for a wall cluster. |
| `wall_min_eig_ratio` | `4.5` | Minimum length-to-width elongation ratio (distinguishes thin walls from square blobs). |
| `wall_alt_l_maj_m` | `7.5` | Alternate rule: very long barrier length (`m`). |
| `wall_alt_max_l_min_m` | `2.5` | Alternate rule: maximum thickness (`m`) for a long thin wall band. |
| `wall_band_min_span_y_m` | `6.5` | Minimum longitudinal span (`m`) for column-band wall scanning along the road edge. |
| `wake_guard_max_abs_x_m` | `4.0` | Lateral zone where perpendicular smeared wakes (crossing pedestrians) are guarded from being called `WALL`. |
| `wake_guard_min_angle_to_road_deg` | `55.0` | Clusters angled `>= 55°` across the road inside `±4 m` are blocked from `WALL` labeling. |

### 4.4 `FOLIAGE_CURB` (Asymmetric Safety Rule)
| Parameter | Value | Plain-English Meaning |
| :--- | ---: | :--- |
| `foliage_min_log_odds` | `1.2` | Lower occupancy bar so sparse roadside trees are still detected as foliage curb. |
| `foliage_min_hits` | `1.2` | Lower persistence bar for patchy tree lines. |
| `foliage_max_excess_snr_db` | `4.5` | Upper brightness cap — bright metallic objects (`> 4.5 dB`) cannot be suppressed as foliage. |
| `foliage_max_solid_hits` | `3.1` | **Safety cap:** Solid walls (`>= 3.2+` hits/cell) stay `WALL` and are NEVER downgraded to `FOLIAGE_CURB`. |
| `foliage_min_d_center_m` | `2.3` | Keeps foliage suppression strictly outside the `±2.2 m` safety shield. |
| `foliage_min_cells` | `3` | Minimum cells needed so 1–2 cell random noise isn't grouped into a foliage polygon. |
| `foliage_min_span_y_m` | `2.5` | Minimum roadside length (`m`) along the curb. |
| `foliage_ccl_dy_rad` | `4` | Longitudinal gap bridge (`4 × 0.5 m = 2.0 m`) to link spaced trees into one tree line. |
| `foliage_ccl_dx_rad` | `3` | Lateral gap bridge (`3 × 0.5 m = 1.5 m`) across deep bushes. |

### 4.5 Range-Adaptive `POLE_EXEMPT` Rescue & Speck Hygiene
| Parameter | Value | Plain-English Meaning |
| :--- | ---: | :--- |
| `pole_near_snr_min_db` | `6.8` | Near-range (`< 12 m`) minimum excess SNR to rescue a metallic pole embedded in a wall. |
| `pole_near_log_odds_min` | `5.2` | Near-range minimum occupancy confidence for a pole peak. |
| `pole_mid_range_start_m` | `12.0` | Distance (`m`) where relaxed mid-range pole rescue thresholds begin. |
| `pole_mid_snr_min_db` | `7.5` | Mid-range (`>= 12 m`) minimum excess SNR for a pole peak. |
| `pole_mid_log_odds_min` | `3.8` | Mid-range relaxed log-odds (compensates for radar beam widening at `12–30 m`). |
| `pole_snr_var_max_db2` | `45.0` | Maximum allowed brightness flicker (`dB²`) — rejects flickering foliage spikes. |
| `pole_local_contrast_min_db` | `2.8` | Pole peak must shine at least `+2.8 dB` brighter than surrounding wall cells. |
| `suppress_weak_boundary_specks` | `true` | Enables cleanup of tiny 1–2 cell specks stuck right on the road boundary edge. |
| `weak_boundary_max_cells` | `2` | Maximum size (`cells`) eligible for weak boundary-speck cleanup. |
| `weak_boundary_max_hits` | `2.8` | Maximum persistence (`hits`) eligible for weak boundary-speck cleanup. |

---

## 5. Parameter Reference: `radar_sensor_profile.json`

Every section of `app/src/main/assets/radar_sensor_profile.json` explained simply:

### 5.1 `polar_noise_model` (Measurement Accuracy & Static/Moving Gate)
| Parameter | Value | Plain-English Meaning |
| :--- | ---: | :--- |
| `sigma_r_m` | `0.05` | Range measurement standard deviation (`5 cm`) used by EKF & clustering. |
| `sigma_theta_deg_boresight` | `0.467` | Azimuth angle noise (`deg`) straight ahead at `0°`. |
| `sigma_theta_sec2_coeff` | `1.0` | Scales angular uncertainty wider off-boresight as `1 / cos²(θ)`. |
| `sigma_vr_mps_floor` | `0.363` | Baseline Doppler velocity noise floor (`m/s`) from FFT bin width. |
| `static_doppler_99p5_mps` | `0.65` | 99.5th percentile stationary jitter — points slower than this stay static. |
| `moving_world_vr_static_gate_mps` | `1.1` | Slightly wider static gate while ego is moving (absorbs minor CAN/IMU lag). |

### 5.2 `z_trust_model` (Elevation / Height Trust)
| Parameter | Value | Plain-English Meaning |
| :--- | ---: | :--- |
| `sigma_z0_m` | `0.3463` | Base vertical (`Z`) scatter at short range (`m`). |
| `sigma_z_per_meter_range` | `0.12539` | How fast vertical error grows with distance (`~12.5 cm` per meter of range). |
| `reliable_max_range_m` | `10.0` | Beyond `10–12 m`, radar height `Z` becomes too noisy to trust for overhead bridges. |
| `overhead_z_min_m` / `ground_z_max_m` | `2.4` / `2.1` | Height bands separating overhead gantries from ground vehicles. |
| `use_z_in_dbscan` | `false` | Proved that clustering in 3D `Z` shatters single cars into multiple pieces — kept 2D. |

### 5.3 `antenna_rcs_model` (Signal Brightness & Foliage Texture)
| Parameter | Value | Plain-English Meaning |
| :--- | ---: | :--- |
| `azimuth_grid_deg` & `two_way_gain_lut_db` | `-60°..+60°` (25 pts) | Empirical 2-way antenna sensitivity curve used to compute angle-invariant `excess_snr_db`. |
| `fit_k_az_db_per_rad2` | `11.969` | Smooth parabolic fit to the antenna roll-off curve. |
| `boresight_ref_rcs_db` | `76.67` | Reference metallic RCS baseline straight ahead. |
| `empirical_snr_vs_log10r_slope_db_per_dec` | `-4.35` | Measured SNR drop per 10× range (flatter than `-40` due to DSP Range-CFAR). |
| `rcs_foliage_upper_db` / `rcs_signboard_specular_db` | `60.45` / `80.0` | Empirical brightness ceiling for leaves vs. bright metallic signboards. |
| `foliage_snr_temp_std_min_db` | `2.77` | Minimum frame-to-frame brightness flicker (`dB`) typical of swaying foliage. |
| `foliage_micro_doppler_min_mps` | `0.29` | Minimum residual velocity wiggle (`m/s`) typical of wind-blown leaves. |

### 5.4 `multipath_gates` (Non-Destructive Ghost Tagging)
| Parameter | Value | Plain-English Meaning |
| :--- | ---: | :--- |
| `sidelobe_dr_m` / `dvr_mps` / `min_daz_deg` / `min_dsnr_db` | `0.8` / `0.35` / `8.0` / `10.0` | Tags faint angular ghosts (`>= 10 dB` weaker, `>= 8°` away) at the same range & speed as a bright target. |
| `double_bounce_dr_m` / `dvr_mps` / `max_daz_deg` | `1.5` / `0.6` / `6.0` | Tags radar echoes bouncing behind a strong front reflector. |
| `wake_behind_min/max_m` / `max_daz_deg` / `min_dsnr_db` | `1.0–7.0` / `3.5` / `6.0` | Tags faint trailing clutter wakes behind moving cars/trucks. |

### 5.5 `class_x_range_priors_lut` (Vision-Matched Radar Signatures)
Aggregated automatically across 12 YOLO26 Vision sessions for `truck_bus`, `car`, `two_wheeler`, and `person` across 4 range bins (`0–15 m`, `15–30 m`, `30–50 m`, `50–80 m`): records typical point count (`num_points_p50`), brightness quartiles (`rcs_raw_p25/50/75`), physical footprint (`extent_xy_p50_m`), and SNR spread (`snr_std_p50_db`).

---

## 6. Quick Q&A Note: Why Did `-15° to -20°` Spike in the Dec 23 Corner Reflector Plot?

We audited the three Dec 23 corner-reflector logs (`session_20261223_121519`, `122525`, `123036`) against the 27-drive fleet LUT (`586,539` frames):
- **It is NOT an antenna pattern lobe.** In the 27-drive fleet LUT (`radar_sensor_profile.json`), left-side gain rolls off smoothly and monotonically (`0° = 0.0 dB`, `-5° = +0.17 dB`, `-10° = -2.44 dB`, `-15° = -6.70 dB`, `-20° = -9.01 dB`).
- **Root cause = test-site sampling & reflector aiming bias on the left side:**
  1. In `session_20261223_121519`, a bright stationary background reflector at **`-20°` (`19.7 m`)** generated **`60,662` detections** (`16×–20×` more samples than adjacent bins!).
  2. In `session_20261223_123036` (the cross-track sweep), **`-15°`** had **`8,215` moving detections** (the highest moving count of any angle) when the handheld trihedral faced directly toward the radar, whereas `+5°..+35°` had far fewer samples and slight aiming tilt.
- **Takeaway for the presentation:** The smooth **Day-0 Fleet LUT** represents true average antenna roll-off; the **Corner Reflector P90** validates the `-33.1 dB/dec` constant-target range law (vs. `-40 dB/dec` ideal $R^{-4}$) and `±54.3°` DSP FOV cutoff.
