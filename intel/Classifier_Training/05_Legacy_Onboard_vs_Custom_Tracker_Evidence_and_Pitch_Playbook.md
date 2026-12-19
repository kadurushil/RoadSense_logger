# Legacy Onboard vs. Custom Dual-Path Tracker — Quantitative Evidence & Presentation Playbook

> **Module Scope:** Hard Vision-grounded benchmark metrics comparing TI's legacy Onboard TLV 3 tracker against RoadSense's Custom Dual-Path + DOGMa perception engine, plus a ready-to-build 10-slide engineering & leadership presentation blueprint.  
> **Navigation Hub:** [`00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md`](00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md)  
> **Benchmark Sources:** [`bench_20261209_172815.json`](../../reports/phase2_benchmarks/bench_20261209_172815.json), [`scene_classifier_scorecard.json`](../../reports/phase2_benchmarks/scene_classifier_scorecard.json), `session_20261216_165154` (43,150 fr), `session_20261217_170854` (21,770 fr)  
> **Last Updated:** 2026-12-19  

---

## 1. Hard Quantitative Proof: Head-to-Head vs. Legacy Onboard TLV 3

### 1.1 Vision-Grounded Detection & Range Recall (`session_20261209_172815`, 28,176 frames)
Evaluated directly against independent **YOLO26 + Dynamic IPM 3D Vision Ground Truth** (`bench_20261209_172815.json`):

| Benchmark Metric | Legacy Onboard TLV 3 | Custom Dual-Path + DOGMa | Delta / Advantage |
| :--- | ---: | ---: | :--- |
| **Standstill Stationary Vehicles / Frame** (`2,919` stop frames) | `0.028` | **`2.391`** | **85× better standstill awareness** (Onboard nearly blind stopped!) |
| **Stationary Vision Recall (%)** | `40.64%` | **`49.74%`** | **+9.10 pts** (+22.4% relative) |
| **Long-Range Recall `40–70 m` (%)** | `38.05%` | **`53.84%`** | **+15.79 pts** (+41.5% relative) |
| **Mid-Range Recall `20–40 m` (%)** | `46.85%` | **`50.37%`** | **+3.52 pts** |
| **Near-Range Recall `0–20 m` (%)** | `66.91%` | **`68.07%`** | **+1.16 pts** |
| **Overall Vision Recall (%)** | `61.23%` | **`63.40%`** | **+2.17 pts** |
| **Dynamic In-FOV Unmatched False Positives (%)** | `66.22%` | **`59.04%`** | **−7.18 pts** fewer ghost dynamic tracks |
| **Longitudinal MAE `<= 35 m` (m)** | `1.839 m` | **`1.814 m`** | Tighter range accuracy |
| **Lateral MAE `<= 35 m` (m)** | `0.769 m` | **`0.750 m`** | Tighter lateral accuracy |

> **Why Onboard TLV 3 Drops Standstill Cars (`0.028/frame`):**  
> Classic radar GTRACK discards zero-Doppler points below a hard static speed floor to avoid wall clutter—rendering the onboard tracker virtually blind to stationary cars right ahead at traffic lights. DOGMa preserves every in-path stationary car (`HARD_GUARD` / `PARKED_VEHICLE`) while suppressing side walls & foliage!

---

### 1.2 Static Clutter Rejection & Semantic Purity (`20261216` & `20261217`)
Following Plan `#132C Part 2` (Scene Classifier + Free-Space Corridor), `Part A` Arbitration, and Plan `#136` Stage 2D `TrackPromotionGate`:

| Validation Study | Before | After | Key Win |
| :--- | ---: | ---: | :--- |
| **`20261216` (`43,150` fr): False Static-Only `D*` Frames** | `15,959` | **`362`** | **−97.7%** phantom moving tracks on static clutter |
| **`20261216`: Pure-Static `D*` Unique IDs** | `571` | **`51`** | **−91.1%** |
| **`20261216`: `D* ↔ S*` Dual-Track Overlaps** | `3,458` | **`260`** | **−92.5%** single-owner arbitration |
| **`20261216`: `D* ↔ SceneAnalyzer` Overlaps** | `13,124` | **`2,210`** | **−83.2%** |
| **`20261216` + XVal `20261209`: Scenario Scorecard** | — | **`11 / 11` PASS** | Walls, corners, poles, foliage, crossing VRU, creep |
| **`20261217` (`21,770` fr): Stage 2D Clutter Reduction** | `73,008` | **`57,196`** | **−21.7%** total tracks (`−36.8%` `S*`) |
| **`20261217`: `PARKED_VEHICLE` Wall/Foliage Leaks** | `302` (`208 W + 61 F + 33 B`) | **`1`** (`1 W + 0 F + 0 B`) | **99.8% genuine purity** (`4,536 / 4,544`) |

---

## 2. Structural Advantages Legacy Onboard Can Never Match As-Is

1. **DSP Elevation Sign Discovery (`z_sign = -1.0`):** Legacy firmware outputs `-sin(el)` from `dss_data_path.c`; our pipeline fixes it deterministically and guards overhead gantries with empirically calibrated `z_trust_weight(R)`.
2. **Direct VCU CAN Wheel Speed (`VCU_Vehicle_Info3`):** Eliminates the `>= 200 ms` IIR lag and freezing present in radar TLV 5 CAN echo, plus 4-tier IMU/RANSAC/ZUPT fallback.
3. **BPM & Azimuth Sidelobe Immunity:** Explicit geometric guards stop `±15.18 m/s` BPM V-line ghosts and `±36°` unwindowed azimuth FFT sidelobe edge tracks (`D1100`, `D4348`, `D5676`).
4. **ADAS-Ready Perception Contract:** Downstream FCW / AEB / BSD controllers no longer need heuristic clutter filtering—they consume **confirmed/coasted objects** in 7 semantic classes (`VEHICLE`, `VRU`, `PARKED_VEHICLE`, `STATIC_HAZARD`, `POLE`, `WALL_BARRIER`) with `IN_PATH`/`ADJACENT_LANE` zones + `20 Hz` curved `drivable_length_m`.

---

## 3. 10-Slide Team & Leadership Presentation Blueprint

| Slide | Title | Core Message & Visuals to Include | Detailed Reference |
| :---: | :--- | :--- | :--- |
| **1** | **Why Replace Legacy Onboard Tracking?** | Onboard failures on Indian roads: `0.028/fr` standstill blindness, `200 ms` CAN IIR lag, wall/tree ghost clutter | [`Tracker_changelog.md`](../RADAR_PROCESSING/Tracker_changelog.md) |
| **2** | **Data-Driven Sensor Characterization** | **34 drives / 501,583 frames / 9 Vision MCAPs** → `0.65 m/s` noise floor, 25-pt gain LUT, `z_sign = -1` | [`02_Radar_Sensor...`](02_Radar_Sensor_Characterization_and_Classifier_Training_Deep_Dive.md) |
| **3** | **Dual-Path Perception Architecture** | Mermaid diagram: `EgoMotion` → `Preprocessor` → Parallel `DOGMa` + `6D IMM-EKF` → `Stage 2D` | [`Dual_Path_DOGMa_Tracker...`](Dual_Path_DOGMa_Tracker_Architecture_Deep_Dive.md) |
| **4** | **Ego Motion & Multipath Physics** | 4-tier kinematics (`VCU_Info3` → `IMU` → `RANSAC` → `ZUPT`) + 6 multipath artifact tags (BPM, sidelobe, wake) | [`Dual_Path...`](Dual_Path_DOGMa_Tracker_Architecture_Deep_Dive.md) |
| **5** | **DOGMa Occupancy Grid & Road Corridor** | $120 \times 160$ (`0.5 m`) grid math, free-space ray carving, `ZONE_BEYOND_STRUCTURE` alley safety, curved `drivable_length_m` | [`04_DOGMa_Occupancy...`](04_DOGMa_Occupancy_Grid_Mathematics_and_Road_Corridor.md) |
| **6** | **Weak-Supervision Scene Classifier** | `EVENT → BRAKE` manifest (W1–W8), 6-feature physics fingerprint, asymmetric foliage rule (`F*`), `POLE_EXEMPT` rescue (`ID 7082`) | [`01_DOGMa_Scene...`](01_DOGMa_Scene_Classifier_Training_and_Calibration_Guide.md) & [`03_Scene_Analyzer...`](03_Scene_Analyzer_Classifier_Training_and_Presentation_Guide.md) |
| **7** | **6D IMM-EKF & Dual-Path Arbitration** | Polar DBSCAN + world-velocity `CV/CA` IMM-EKF + `Stage 6B` static dominance + `Part A` OBB exclusion (**−97.7%** false `D*`) | [`07_GTRACK_IMM_EKF...`](07_GTRACK_IMM_EKF_Polar_DBSCAN_and_Arbitration_Deep_Dive.md) |
| **8** | **Stage 2D Perception Sensor Contract** | 1:1 consolidation, wall veto (`S15165` gone), strict `PARKED_VEHICLE` (**99.8%** purity), `POLE`/`WALL_BARRIER` promotion | [`136_plan_...`](../Implementations/07_PERCEPTION_AND_VALIDATION/136_plan_perception_sensor_object_promotion_and_adas_contract.md) |
| **9** | **Quantitative Benchmarks & Foxglove A/B** | Head-to-head table (`+15.8 pts` 40–70m recall, `+9.1 pts` static recall, `11/11` scenarios) + Foxglove video clips | Section 1 above + [`bench_20261209_172815.json`](../../reports/phase2_benchmarks/bench_20261209_172815.json) |
| **10** | **C++17 Real-Time Engine & Rollout Roadmap** | **`0.245 ms/frame`** C++17 (`16.3×` speedup), live Android NDK OpenGL BEV (`Onb/Cust/Dual` + `Struct ON`), Phase 3 FCW/BSD next | [`08_CPP17_Core...`](08_CPP17_Core_Android_NDK_Live_BEV_and_MCAP_Pipeline.md) |
