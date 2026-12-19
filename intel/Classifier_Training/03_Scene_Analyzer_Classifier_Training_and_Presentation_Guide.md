# Scene Analyzer Classifier & Tracker Upgrade — Calibration & Team Presentation Guide

> **Document Purpose:** Presentation-ready deep-dive explaining how the DOGMa `SceneStructureAnalyzer` and Stage 2D `TrackPromotionGate` were trained/calibrated, every exact threshold in `scene_structure_profile.json`, measured before/after field results, and the executive case for replacing the legacy onboard tracker.  
> **Navigation Hub:** [`00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md`](00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md)  
> **Companion Documents:**  
> - Runtime Architecture: [`Dual_Path_DOGMa_Tracker_Architecture_Deep_Dive.md`](Dual_Path_DOGMa_Tracker_Architecture_Deep_Dive.md)  
> - Radar Physics Characterization: [`02_Radar_Sensor_Characterization_and_Classifier_Training_Deep_Dive.md`](02_Radar_Sensor_Characterization_and_Classifier_Training_Deep_Dive.md)  
> - Raw Scenario Field Log (W1–W11): [`01_DOGMa_Scene_Classifier_Training_and_Calibration_Guide.md`](01_DOGMa_Scene_Classifier_Training_and_Calibration_Guide.md)  
> **Active Profile:** [`reports/phase2_benchmarks/scene_structure_profile.json`](../../reports/phase2_benchmarks/scene_structure_profile.json) (`version: 132c-v2`)  
> **Last Updated:** 2026-12-19  

---

## 1. Executive Summary: Why Replace the Legacy Onboard Tracker?

| Capability | Legacy Onboard TLV 3 Tracker | RoadSense Dual-Path + DOGMa Tracker |
| :--- | :--- | :--- |
| **Static Wall / Foliage Rejection** | Weak — roadside walls & trees spawn drifting tracks | **Dedicated DOGMa + `SceneStructureAnalyzer`** separates `WALL`, `BUILDING`, `FOLIAGE_CURB`, `POLE_EXEMPT`, `HARD_GUARD` |
| **Ego-Motion Resilience** | Depends on IIR-lagged radar CAN echo (can get stuck) | **4-Tier Kinematics:** Direct VCU Wheel Speed → Phone 200 Hz IMU → Pure Radar RANSAC → Grade-Safe ZUPT |
| **Semantic Object Classes** | Generic clusters / point tracks | **7 ADAS-Ready Classes:** `VEHICLE`, `VRU`, `PARKED_VEHICLE`, `STATIC_HAZARD`, `POLE`, `WALL_BARRIER`, `UNKNOWN` |
| **Clutter / ADAS Separation** | Downstream FCW/BSD must filter clutter itself | **Stage 2D `TrackPromotionGate`:** Zero `FOLIAGE_CURB` in object list; **1:1** consolidation; `IN_PATH`/`ADJ`/`OUTER` zones |
| **Drivable Free-Space** | None | **20 Hz Curved Corridor** (`drivable_length_m`, `blocked_by`, carved `x_left_free/x_right_free`) |
| **Compute & Portability** | Locked on DSP | **Shared C++17 Core:** `0.245 ms/frame` on PC (`>16×` faster than Python); runs live on Android ARM via NDK JNI |

---

## 2. How the Scene Analyzer Classifier Was "Trained" (Weak Supervision)

Rather than labeling tens of thousands of radar points manually, we used **Region-Level Weak Supervision** (`calibrate_scene_priors.py`):

1. **Operator Bookmarks (`EVENT → BRAKE`):** During field drives (`session_20261216_165154`), the driver bookmarked clean physical scenarios: straight wall + foliage, building corner + side alley, isolated light poles, dense/sparse tree lines, parked shoulder car, crossing pedestrians, and standstill→creep→stop.
2. **Region Manifest (`scenario_manifest_20261216_165154.json`):** Each window specifies spatial regions (e.g., *"left `[-8, -2] m` = wall, right `[3.5, 8] m` = foliage"*) and Watch IDs (`S11285`, `S11289`, `W919`, `S11405`, `S12134`, `S14373`).
3. **Physics Feature Extraction:** Replaying DOGMa extracts 6 physical descriptors per cluster:
   - Geometry & solidity (`L_maj`, `L_min`, `area_m2`, `eig_ratio`, `solidity`)
   - Temporal persistence (`hits/cell`, `log_odds`)
   - Behind-object free-space ray shadow (`behind_free_frac`)
   - SNR texture (`snr_mean`, `snr_var`, local peak contrast)
   - Road-tangent alignment (`delta_road_angle_deg`)
   - Neighborhood patchiness along the outer curb
4. **Cross-Validated Scorecard (`11/11` Pass):** Every tuned threshold in `scene_structure_profile.json` is automatically verified against all 8 scenarios on `session_20261216_165154` **plus** cross-validated on `session_20261209_172815` (narrow alley `3141–3840` and metallic light pole `ID 7082`).

---

## 3. Exact Calibrated Thresholds (`scene_structure_profile.json`, `132c-v2`)

Every threshold below is physically grounded in the empirical P10/P50/P90 separation measured in [`01_DOGMa_Scene_Classifier_Training_and_Calibration_Guide.md`](01_DOGMa_Scene_Classifier_Training_and_Calibration_Guide.md):

### 3.1 Safety & Corridor Geometry
| Parameter | Value | Physical Justification |
| :--- | ---: | :--- |
| `hard_inner_gate_m` | **`2.2 m`** | Never suppresses parked cars, dead-ahead walls, or VRUs directly in ego's path |
| `corridor_min/max_half_width_m` | **`2.2 – 10.0 m`** | Independent left/right EMA-smoothed widths (`alpha = 0.2`) handle asymmetric roads cleanly |

### 3.2 `BUILDING` & Corner Absorption
| Parameter | Value | Physical Justification |
| :--- | ---: | :--- |
| `bldg_min_d_center_m` | **`2.5 m`** | Keeps buildings outside the hard inner safety gate |
| `bldg_min_l_min_m` / `bldg_min_area_m2` | **`2.4 m` / `8.5 m²`** | Separates deep building facades from thin walls/cars |
| `bldg_alt_l_maj_m` / `bldg_alt_l_min_m` | **`4.5 m` / `2.6 m`** | Alternate compact facade footprint |
| `corner_min_d_center_m` | **`3.8 m`** | Absorbs oblique building-corner stubs (e.g., `S11405`) adjacent to walls/buildings |
| `corner_min_hits` / `corner_max_behind_free_frac` | **`2.4` / `0.25`** | Must be persistent & cast a solid ray-shadow (leaves open side alleys drivable!) |

### 3.3 `WALL` & Crossing-Wake Protection
| Parameter | Value | Physical Justification |
| :--- | ---: | :--- |
| `wall_min_d_center_m` | **`2.3 m`** | Parallel side walls sit outside the `±2.2 m` safety gate |
| `wall_min_l_maj_m` / `wall_min_eig_ratio` | **`5.5 m` / `4.5`** | Continuous elongated barrier (brick/concrete walls measured `er = 42–64`) |
| `wall_alt_l_maj_m` / `wall_alt_max_l_min_m` | **`7.5 m` / `2.5 m`** | Very long thin wall band (`wall_band_min_span_y_m = 6.5 m`) |
| `wake_guard_max_abs_x_m` / `min_angle_deg` | **`4.0 m` / `55°`** | Prevents a crossing pedestrian's smeared DOGMa wake (e.g., `W9404`) from being called a `WALL` |

### 3.4 `FOLIAGE_CURB` (Asymmetric Safety Rule)
> **Locked Safety Rule:** Foliage misclassified as `WALL` is acceptable; a real solid `WALL` misclassified as `FOLIAGE_CURB` is **never** acceptable.

| Parameter | Value | Physical Justification |
| :--- | ---: | :--- |
| `foliage_min_log_odds` / `foliage_min_hits` | **`1.2` / `1.2`** | Un-blindfolds sparse trees (measured P50 `lo = 1.85, hits = 1.56`) |
| `foliage_max_solid_hits` | **`3.1`** | **Asymmetric guard:** Solid masonry walls (`>= 3.28–5.46` hits/cell) **stay `WALL`** |
| `foliage_max_excess_snr_db` | **`4.5 dB`** | Excludes bright metallic reflectors |
| `foliage_ccl_dy_rad` / `dx_rad` | **`4` / `3` cells** | Bridges `2.0 m` longitudinal / `1.5 m` lateral gaps between sparse trees |
| `foliage_min_cells` / `foliage_min_span_y_m` | **`3` / `2.5 m`** | Rejects isolated noise specks |

### 3.5 Range-Adaptive `POLE_EXEMPT` Rescue
Rescues compact high-contrast metallic poles (e.g., `ID 7082`, `S12134`) embedded inside wall bands **without** rescuing car bumpers or wall endpoints:
- **Near (`< 12 m`):** `snr >= 6.8 dB`, `log_odds >= 5.2` (must sit on `wall_mask`).
- **Mid-range (`>= 12 m`):** `snr >= 7.5 dB`, `log_odds >= 3.8` (rescues poles at `15–25 m` despite beam-spread lower hits/cell).
- **Anti-False-Positive Filters:** `snr_var < 45.0 dB²`, local wall contrast **`>= +2.8 dB`**, compact footprint (`<= 2` cells in Y/X), and no attached non-wall vehicle body (`non_wall_cnt < 3`).

---

## 4. Measured Validation Results (For Your Presentation Slides)

### 4.1 Plan `#132C Part 2` + Part A Arbitration (`session_20261216_165154`, 43,150 frames)
| Metric | Before | After | Improvement |
| :--- | ---: | ---: | ---: |
| **Scene Classifier Scorecard (W1–W11 + XVal)** | — | **`11 / 11` PASS** | Full coverage |
| **Static-Only `D*` Frames (False Moving Clutter)** | 15,959 | **362** | **−97.7%** |
| **Pure-Static `D*` Unique Track IDs** | 571 | **51** | **−91.1%** |
| **`D* ↔ S*` Overlapping Track Pairs** | 3,458 | **260** | **−92.5%** |
| **`D* ↔ SceneAnalyzer` Overlaps** | 13,124 | **2,210** | **−83.2%** |

### 4.2 Stage 2D `TrackPromotionGate` Audit (`session_20261217_170854`, 21,770 frames)
After fixing `FOLIAGE_CURB` MCAP serialization, adding DOGMa wall/foliage veto on `S*`, 1:1 `HARD_GUARD` consolidation, and tightening `PARKED_VEHICLE` criteria (`2.8–9.5 m × >= 1.2 m`, `area >= 3.5 m²`, `excess_snr >= 3.0 dB`):

| Metric | Initial Stage 2D | Refined Stage 2D (`v3`) | Impact |
| :--- | ---: | ---: | ---: |
| **Total `/radar/custom_tracks` Observations** | 73,008 | **57,196** | **−21.7%** clutter removed |
| **DOGMa Static (`S*`) Observations** | 48,768 | **30,829** | **−36.8%** |
| **`PARKED_VEHICLE` Observations** | 9,784 | **4,544** | **−53.6%** (strict metallic car gate) |
| **`PARKED_VEHICLE` Leaking From `WALL`** | 208 | **1** | **−99.5%** |
| **`PARKED_VEHICLE` Leaking From `FOLIAGE`** | 61 | **0** | **−100.0%** |
| **`PARKED_VEHICLE` Leaking From `BUILDING`** | 33 | **0** | **−100.0%** |
| **`PARKED_VEHICLE` On Genuine `HARD_GUARD`/`ROAD_OBJ`** | 8,991 / 9,784 (91.9%) | **4,536 / 4,544 (99.8%)** | **99.8% purity** |
| **Total `POLE` Observations (`S* + P20001+`)** | 7,127 | **3,815** | **−46.5%** cleaner poles |

---

## 5. Presentation Storyline & Anticipated Team Q&A

### Recommended 6-Slide Narrative
1. **The Problem:** Why legacy onboard TLV 3 fails in Indian urban corridors (walls, foliage, CAN IIR lag, zero semantic context).
2. **Evidence-Driven Physics (`radar_sensor_profile.json`):** 34 sessions / 501,583 frames + 9 Vision MCAPs → real noise floors, 25-point antenna LUT, and `z_sign = -1.0` fix.
3. **Dual-Path + DOGMa Architecture:** Show the Mermaid pipeline from [`Dual_Path_DOGMa_Tracker_Architecture_Deep_Dive.md`](Dual_Path_DOGMa_Tracker_Architecture_Deep_Dive.md) (dynamic IMM-EKF + static DOGMa + Stage 2D arbitration).
4. **Weak-Supervision Training (`SceneStructureAnalyzer`):** Region-level `EVENT → BRAKE` windows + asymmetric foliage safety rule + `11/11` scorecard.
5. **Before vs. After Proof:** Show the **`−97.7%` false dynamic clutter** and **`99.8%` `PARKED_VEHICLE` purity** tables above + side-by-side Foxglove clips.
6. **Production Readiness:** Zero-heap C++17 core running at **`0.245 ms/frame`** on PC and live on Android NDK JNI alongside the onboard tracker for real-time A/B validation.

### Anticipated Tough Questions & Crisp Answers
- **Q: *"Why not just use a deep neural network instead of DOGMa + physics thresholds?"***  
  *A:* Stage A gives **100% interpretable, certifiable safety gates** (`±2.2 m` Hard Inner Gate, asymmetric wall/foliage rule), runs at `0.245 ms/frame` with zero GPU/NPU, and produces the exact labeled 6-feature dataset needed if we drop in a tiny ML classifier later (Stage B).
- **Q: *"What if a parked car is low-reflection or a pedestrian walks perpendicular with zero Doppler?"***  
  *A:* In-path (`<= 2.2 m`) targets use a relaxed `max_lo >= 2.0` gate and preserve `1`-cell detections. Perpendicular zero-Doppler pedestrians are handled by cross-cell lateral displacement promotion (`S* → D*`).
- **Q: *"Can this ever suppress a real vehicle directly ahead of us?"***  
  *A:* No—the **`±2.2 m` Hard Inner Safety Gate** (`HARD_GUARD`) unconditionally protects any target in ego's curved path from wall/foliage/boundary suppression.
- **Q: *"Why does the DOGMa grid look slightly smeared below 20 km/h?"***  
  *A:* Sub-cell bilinear diffusion at `0.07–0.20 m/frame` (`14%–40%` of a `0.5 m` cell). Peaks and tracks remain accurate; integer-cell shift accumulation can be added later if desired.
- **Q: *"Does this risk corrupting our logged flight data?"***  
  *A:* Never. Raw `radar_frames.bin` is strictly read-only; the custom tracker runs in parallel for live comparison and offline replay.
