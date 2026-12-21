# Walkthrough — Plan #137 Phase 1: Python Custom Radar Tracker Readability & Modularization

## Summary

Refactored `tools/radar_perception_core/` for manual readability and single-file tuning with **zero behavioral changes**, verified to **100% exact parity (`abs_tol=1e-12`) across all 16,192 real-drive frames** of `session_20261210_150621` (plus all 36 unit & native C++ parity tests).

---

## Changes Made

### 1. Pre/Post Refactor Parity Verification Tool
- **Created** [verify_refactor_parity.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/verify_refactor_parity.py)
  - Replays a real session through either `--backend python` or `--backend native` with aligned VCU CAN wheel speeds.
  - Dumps/compares per-frame SHA-256 hashes of all `PointAnnotations` arrays, `zone_grid`, corridor arrays, and periodic `OccupancyGridSnapshot`s, plus exact field-by-field checks on `EgoState`, all `TrackOutput` objects, and all `SceneStructureDetection` objects (`abs_tol=1e-12`, NaN-normalized).
  - Pre-refactor baselines saved in scratch for both Python and C++ native (ready for Phase 2):
    - `baseline_python_session_20261210_150621.json.gz` (9.98 MB, 16,192 frames)
    - `baseline_native_session_20261210_150621.json.gz` (9.91 MB, 16,192 frames)

### 2. Single-Source Centralized Tuning File
- **Created** [tuning.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tuning.py) (`566` lines)
  - Holds every tunable algorithm constant, threshold, gate, EMA alpha, noise sigma, and lifecycle parameter in one place via `TrackerTuning` and `DEFAULT_TUNING`, organized by pipeline stage:
    - `EgoMotionTuning`
    - `PhysicsTuning`
    - `OccupancyGridTuning`
    - `SceneAnalyzerTuning`
    - `PolarDbscanTuning`
    - `ImmEkfTuning`
    - `GtrackTuning`
    - `TrackPromoterTuning`
    - `EngineArbitrationTuning`
  - Includes `use_json_profiles: bool = True` toggle to optionally bypass `radar_sensor_profile.json` and `scene_structure_profile.json` during rapid experiments.

### 3. Clean Subpackages (Option A — No Duplicate Flat Files)
Deleted the 7 old flat monoliths (`ego_motion.py`, `physics_preprocessor.py`, `occupancy_grid.py`, `road_corridor.py`, `polar_dbscan.py`, `gtrack_dynamic_tracker.py`, `track_promoter.py`) and replaced them with focused subpackages mirroring `app/src/main/cpp/radar_perception_core/src/`:

| Subpackage | Module | Lines | Responsibility |
| :--- | :--- | :---: | :--- |
| **Root** | [tuning.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tuning.py) | 566 | Single-source centralized tuning dataclasses |
| **Root** | [engine.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/engine.py) | 222 | Orchestrator (`RadarPerceptionEngine(profile, tuning)`) |
| **Root** | [\_\_init\_\_.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/__init__.py) | 79 | Re-exports public API, `TrackerTuning`, `DEFAULT_TUNING`, & stage classes |
| **`ego/`** | [doppler_ransac.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/ego/doppler_ransac.py) | 102 | Deterministic 2-point Doppler RANSAC |
| **`ego/`** | [ego_motion.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/ego/ego_motion.py) | 235 | Tiered CAN/IMU/RANSAC fusion, watchdogs & ZUPT lock |
| **`physics/`** | [multipath_tagger.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/physics/multipath_tagger.py) | 217 | All 6 non-destructive geometric multipath detectors |
| **`physics/`** | [physics_preprocessor.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/physics/physics_preprocessor.py) | 204 | Polar kinematics, Excess SNR, motion gates & FFT-leak veto |
| **`grid/`** | [occupancy_grid.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/grid/occupancy_grid.py) | 323 | 7-channel DOGMa grid, ego warp, carve-out & semantic masks |
| **`grid/`** | [static_tracker.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/grid/static_tracker.py) | 383 | Static obstacle CCL, guardrails, S10001+ & VRU promotion |
| **`scene/`** | [connected_components.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/scene/connected_components.py) | 140 | Shared `extract_ccl`, PCA, behind-free shadow, & OBB helpers |
| **`scene/`** | [structure_classifier.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/scene/structure_classifier.py) | 401 | 5-class mask-first classifier, pole rescue, wall NMS & W*/B*/F* IDs |
| **`scene/`** | [road_corridor.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/scene/road_corridor.py) | 464 | Curved centerline, corridor ray-cast, zone grid & free-space |
| **`scene/`** | [track_promoter.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/scene/track_promoter.py) | 352 | Stage 2D semantic enrichment & ADAS relevance promotion |
| **`tracking/`** | [polar_dbscan.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tracking/polar_dbscan.py) | 95 | 2D polar + Doppler range-adaptive DBSCAN |
| **`tracking/`** | [imm_ekf.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tracking/imm_ekf.py) | 216 | 6D 2-model CV/CA IMM-EKF linear algebra & ego compensation |
| **`tracking/`** | [static_arbitration.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tracking/static_arbitration.py) | 125 | DOGMa static-vs-dynamic overlap, birth gate & Stage 6B pruner |
| **`tracking/`** | [gtrack_manager.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tracking/gtrack_manager.py) | 717 | Polar Mahalanobis allocation, lifecycle, coasting, merge & birth |

`replay_benchmark.py` (`1,193` lines) and `app/src/main/cpp/radar_perception_core/` were left untouched as agreed.

### 4. Tests Updated & Added
- Updated direct submodule imports in [test_perception_core.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tests/test_perception_core.py) and [test_track_promoter.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tests/test_track_promoter.py).
- Added `test_custom_tuning_override_without_mutating_default` verifying that passing a custom `TrackerTuning` overrides stage parameters cleanly without mutating `DEFAULT_TUNING`.

---

## Validation Results

### 1. Real-Log 100% Parity Check (`session_20261210_150621`)
```text
[Parity] Running backend=python on D:\Work\Android_logs\DECEMBER\session_20261210_150621 (max_frames=0, grid_stride=10)...
[+] Direct VCU CAN wheel speed aligned: VCU_Info3=16,192/16,192, VCU_Info1 fallback=0/16,192
[Parity] Done in 103.87s | frames=16,192 | tracks=40,647 | structs=98,625 | grids=1,620 | wheel_speeds=True
[PASS] 100% EXACT MATCH across all 16,192 frames (tracks=40,647, structs=98,625, grids=1,620, abs_tol=1e-12).
```

### 2. Full Unit & Native C++ Parity Suite
```text
Ran 36 tests in 1.836s
OK (skipped=1)
```
*(The 1 skipped test is the optional `session_20261209_172815` path check inside `logs/`.)*

### 3. External Caller Import Smoke Check
```text
ALL IMPORTS OK | default dbscan eps_r_m = 2.0
```
Verified `tools.radar_perception_core`, `replay_benchmark`, `mcap_writers`, `native_engine`, and `calibrate_scene_priors`.

---

## Next Steps (Optional / Phase 2)
- **Optional Python trim:** `tracking/gtrack_manager.py` is currently `717` lines (down from `1,014`). If you want it even smaller (~350 lines), we can extract `point_allocation.py` and `doppler_consistency.py` later.
- **Phase 2 (C++ Mirroring):** Mirror `tuning.py` into `app/src/main/cpp/radar_perception_core/include/tuning_params.hpp`, split `static_tracker.cpp` / `static_arbitration.cpp` to match Python 1:1, rebuild `radar_perception.dll`, and verify 100% parity against the already-captured `baseline_native_session_20261210_150621.json.gz`.
