# RoadSense Custom Radar Perception Core (`tools/radar_perception_core`)

A standalone, zero-SciPy, 20 Hz **Dual-Path Radar Perception Engine** for the TI AWR1843BOOST (MRR120 3-TX BPM-MIMO) radar, engineered 1:1 for parity with the shared C++17 native core (`app/src/main/cpp/radar_perception_core/`).

> **Design Philosophy:** Every major algorithmic block lives in its own focused file, every tunable parameter lives in [`tuning.py`](tuning.py) with inline explanations and safe ranges, and every `.py` file begins with a self-contained header explaining *what* it does, *how* it works, and *where* it improves on the legacy onboard TI TLV3 tracker.

---

## 1. Pipeline Architecture

```text
Raw TLV 1 Point Cloud (xr, yr, zr, vr, snr_db) + Optional EgoHint (CAN / 200 Hz Phone IMU / GNSS)
  │
  ▼
[Stage 0] ego/ (doppler_ransac.py, ego_motion.py)
  │  Tiered Ego-Motion (VCU Wheel Speed + 0ms RANSAC + CAN/Phone Gyro) & Grade-Safe ZUPT Lock
  ▼
[Stage 1] physics/ (physics_preprocessor.py, multipath_tagger.py)
  │  Range-CFAR/Azimuth Excess SNR, Z-Trust, FFT-Leakage Static Veto & 6 Non-Destructive Multipath Flags
  ├──────────────────────────────────────────────────────────────┐
  ▼                                                              ▼
[Stage 2A] grid/ (occupancy_grid.py, static_tracker.py)    [Stage 2B] tracking/ (gtrack_manager.py, imm_ekf.py,
  │  7-Ch 2D DOGMa Grid (120x160 @ 0.5m) + Static S10001+     │           polar_dbscan.py, static_arbitration.py)
  │  & Perpendicular Zero-Doppler VRU Cross-Cell Promotion ──►│  Direct Polar Mahalanobis Allocation -> 6D CV/CA
  ▼                                                           │  IMM-EKF -> 2D Polar DBSCAN Birth -> Static Arbitration
[Stage 2A-2] scene/ (structure_classifier.py, road_corridor.py)
  │  5-Class Mask-First Scene Classifier (BUILDING, WALL, FOLIAGE_CURB, POLE_EXEMPT, ROAD_OBJECT)
  │  & Curved BEV Zone Prior (DRIVABLE_ROAD / ROAD_BOUNDARY / BEYOND_STRUCTURE)
  └──────────────────────────────┬───────────────────────────────┘
                                 ▼
[Stage 2D] scene/track_promoter.py
  │  Dynamic-First OBB Exclusion, Semantic Enrichment (VEHICLE/VRU/PARKED_VEHICLE/POLE/WALL_BARRIER),
  │  Curved ADAS Zone Tagging ([PATH], [ADJ]), & P20001+ Promotion
  ▼
[Stage 2C] scene/road_corridor.py -> compute_drivable_freespace()
     Obstacle-Carved & Horizon-Limited 20 Hz Drivable Free-Space Corridor
```

---

## 2. Directory & 1:1 C++ Navigation Map

| Stage | Python File | C++17 Mirror (`app/src/main/cpp/radar_perception_core/`) | Purpose |
| :--- | :--- | :--- | :--- |
| **Tuning** | [`tuning.py`](tuning.py) | `include/tuning_params.hpp` *(Phase 2)* | **Single source of truth** for all tunable parameters & ranges |
| **Facade** | [`engine.py`](engine.py) | `src/engine.cpp` | Top-level orchestrator (`RadarPerceptionEngine`) |
| **Contracts** | [`data_models.py`](data_models.py) | `include/rpc_types.h` | ISO frame, ID namespaces (`D1..`, `S10001+`, `P20001+`), dataclasses |
| **Profiles** | [`profile.py`](profile.py) | `src/profile/sensor_profile.cpp` | Hardware SNR LUT, Z-trust & JSON profile loaders |
| **Stage 0** | [`ego/doppler_ransac.py`](ego/doppler_ransac.py) | `src/ego/doppler_ransac.cpp` | Deterministic 2-point Doppler RANSAC ego-velocity solver |
| **Stage 0** | [`ego/ego_motion.py`](ego/ego_motion.py) | `src/ego/ego_motion.cpp` | Tiered CAN/IMU/RANSAC fusion, stuck-CAN watchdogs & ZUPT |
| **Stage 1** | [`physics/multipath_tagger.py`](physics/multipath_tagger.py) | `src/physics/multipath_tagger.cpp` | 6 non-destructive multipath & BPM/wall-bounce detectors |
| **Stage 1** | [`physics/physics_preprocessor.py`](physics/physics_preprocessor.py) | `src/physics/physics_preprocessor.cpp` | Excess SNR, lever-arm `world_vr`, motion gates & FFT veto |
| **Stage 2A** | [`grid/occupancy_grid.py`](grid/occupancy_grid.py) | `src/grid/occupancy_grid.cpp` | 7-channel 2D DOGMa occupancy grid, ego warp & carve-out |
| **Stage 2A** | [`grid/static_tracker.py`](grid/static_tracker.py) | `src/grid/static_tracker.cpp` *(Phase 2)* | Static obstacle CCL, guardrails, S10001+ & VRU promotion |
| **Stage 2A-2** | [`scene/connected_components.py`](scene/connected_components.py) | `src/scene/connected_components.cpp` | Shared `extract_ccl`, 2x2 PCA, shadow & OBB geometry |
| **Stage 2A-2** | [`scene/structure_classifier.py`](scene/structure_classifier.py) | `src/scene/structure_classifier.cpp` | 5-class mask-first classifier, pole rescue & `W*/B*/F*` IDs |
| **Stage 2C** | [`scene/road_corridor.py`](scene/road_corridor.py) | `src/scene/road_corridor.cpp` | Curved centerline, ray-cast corridor, zone grid & free-space |
| **Stage 2D** | [`scene/track_promoter.py`](scene/track_promoter.py) | `src/scene/track_promoter.cpp` | Semantic enrichment, ADAS zones & `P20001+` promotion |
| **Stage 2B** | [`tracking/polar_dbscan.py`](tracking/polar_dbscan.py) | `src/tracking/polar_dbscan.cpp` | 2D elliptical polar+Doppler range-adaptive DBSCAN |
| **Stage 2B** | [`tracking/imm_ekf.py`](tracking/imm_ekf.py) | `src/tracking/imm_ekf.cpp` | 6D 2-model CV/CA IMM-EKF + Joseph-form polar update |
| **Stage 2B** | [`tracking/static_arbitration.py`](tracking/static_arbitration.py) | `src/tracking/static_arbitration.cpp` *(Phase 2)* | DOGMa static-vs-dynamic birth gate & Stage 6B pruner |
| **Stage 2B** | [`tracking/gtrack_manager.py`](tracking/gtrack_manager.py) | `src/tracking/gtrack_manager.cpp` | 64-slot GTRACK allocation, sidelobe kill, lifecycle & merge |
| **Tooling** | [`native_engine.py`](native_engine.py), [`build_native.py`](build_native.py), [`mcap_writers.py`](mcap_writers.py), [`sidecar_reader.py`](sidecar_reader.py), [`calibrate_scene_priors.py`](calibrate_scene_priors.py), [`replay_benchmark.py`](replay_benchmark.py), [`verify_refactor_parity.py`](verify_refactor_parity.py) | — | Native DLL ctypes wrapper, CMake builder, Foxglove writers, sidecar decoder, calibration, benchmarking & parity check |

---

## 3. How Custom Tracker Excels Over Old Onboard TI TLV3 Tracker

| Capability | Old Onboard TI MRR120 TLV3 / Legacy | Custom Dual-Path Tracker (`radar_perception_core`) |
| :--- | :--- | :--- |
| **Point Association** | Clustered *before* tracking -> far cars dipping to 1 pt dropped/re-spawned. | **Direct Polar Mahalanobis allocation before DBSCAN** -> retains 1-pt far cars for 15+ frames with zero churn. |
| **Clustering Space** | 3D Cartesian DBSCAN (noisy raw Z caused **20.5%–28.3% cluster shatter** + 80-pt raw SNR cap). | **2D Polar + Doppler elliptical DBSCAN** (`polar_dbscan.py`, zero Z shatter, zero point cap). |
| **Motion Model** | Single-model tracker with Cartesian approximations. | **6D 2-Model CV/CA IMM-EKF** (`imm_ekf.py`) with exact 3x6 polar Jacobian & Joseph covariance updates. |
| **Ego-Motion & Standstill** | Blindly trusted lagged TLV5 CAN speed/yaw; drifted at traffic lights & failed on stuck IMU. | **Tiered fusion** (VCU wheel speed + 0 ms RANSAC + watchdogs) + **Grade-Safe ZUPT** (`0.00 m` grid drift). |
| **Multipath Filtering** | Destructive `detectAndFilterReflections.py` deleted **33.3%** of same-row side-by-side cars. | **Non-destructive 6-detector tagger** (`multipath_tagger.py`) with asymmetric dSNR gates + BPM/angle-FFT sidelobe rejection. |
| **Static World & VRUs** | Stateless; overhead signs caused false braking; blind to `vr ~ 0` crossing pedestrians. | **7-ch DOGMa grid** + Z-trust gantry suppression + **cross-cell VRU promotion** (`static_tracker.py`). |
| **Scene & ADAS Semantics** | Raw unlabelled cuboids; walls/trees bled into lanes. | **5-class `StructureClassifier`** + **curved `TrackPromotionGate`** (`VEHICLE`, `VRU`, `PARKED_VEHICLE`, `POLE`, `WALL_BARRIER`, `[PATH]`/`[ADJ]`). |

---

## 4. Quick Commands

```powershell
# 1. Run all unit & native C++ parity tests
conda run -n roadsense-mcap python -m unittest discover -s tools/radar_perception_core/tests -v

# 2. Build the C++17 native shared library (bin/radar_perception.dll)
conda run -n roadsense-mcap python tools/radar_perception_core/build_native.py

# 3. Verify 100% numerical parity on a real recorded session
conda run -n roadsense-mcap python tools/radar_perception_core/verify_refactor_parity.py --session "D:\Work\Android_logs\DECEMBER\session_20261210_150621" --backend python --compare <baseline.json.gz>

# 4. Run head-to-head replay benchmark (Custom vs. Onboard TLV3)
conda run -n roadsense-mcap python tools/radar_perception_core/replay_benchmark.py --session <session_dir>
```

---

## 5. How to Tune Parameters Safely

1. Open [`tuning.py`](tuning.py). Every parameter has an inline comment explaining its unit, effect, and `[range: ...]` / `[clamp: ...]`.
2. For global defaults, edit the field in `tuning.py`. For isolated experiments, create `t = TrackerTuning()` and pass `RadarPerceptionEngine(tuning=t)`.
3. If you want to override JSON-backed hardware/scene thresholds (`reports/phase1_day0_baseline/radar_sensor_profile.json` or `reports/phase2_benchmarks/scene_structure_profile.json`) directly from code, set `t.use_json_profiles = False`.
