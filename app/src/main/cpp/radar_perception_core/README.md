# RoadSense Native C++17 Radar Perception Core (`app/src/main/cpp/radar_perception_core`)

A standalone, **zero-per-frame-heap-allocation**, 20 Hz **Dual-Path Radar Perception Engine** written in portable C++17 for the TI AWR1843BOOST (MRR120 3-TX BPM-MIMO) radar. Compiled from a single source tree into both the **Android NDK `.so`** (via JNI) and the **PC shared library** (`tools/radar_perception_core/bin/radar_perception.dll`) with 1:1 structural and numerical parity against the Python reference engine ([`tools/radar_perception_core/`](../../../../tools/radar_perception_core/README.md)).

> **Design Philosophy:** Every major algorithmic block lives in its own focused `.hpp`/`.cpp` pair, every tunable constant lives in [`include/tuning_params.hpp`](include/tuning_params.hpp) as `inline constexpr` with inline comments and safe ranges, and every file starts with a self-contained header explaining *what* it does, *how* it works, and *where* it improves over the legacy onboard TI TLV3 tracker.

---

## 1. Zero-GC Fixed-Workspace Design

- **Zero per-frame `new` / `malloc` / `std::vector` resizing:** All grids, track slots, connected-component BFS queues, point scratch arrays, and output structs are pre-allocated once inside `RadarPerceptionEngine` (~1.35 MB per engine instance).
- **Double-buffered SoA occupancy grid:** `grid_buf_[2][7][19200]` keeps 7 channels contiguous in cache for fast SIMD-friendly ego warping and zero-malloc linked-list reverse point-to-cell mapping.
- **Deterministic floating-point:** `CMakeLists.txt` intentionally avoids `-ffast-math` so IEEE `NaN` sentinels, `std::isfinite`, and `std::nearbyint` match Python/NumPy bit-for-bit (`abs_tol = 1e-12`).
- **Thread-safe instance isolation:** No mutable global state — multiple `RpcEngineHandle*` instances can run independently.
- **Android stack safety:** `jni/jni_bridge.cpp` stores scratch output arrays in `JniEngineBox` on the heap so Android worker threads never overflow their 1 MB stack.
- **Stable C ABI:** `include/rpc_api.h` + `include/rpc_types.h` expose pure C99/C11 structs and opaque handles (`extern "C"`) cleanly usable from JNI, Python `ctypes`, or embedded firmware toolchains.

---

## 2. Pipeline Architecture

```text
Raw TLV 1 Point Cloud (xr, yr, zr, vr, snr_db) + Optional RpcEgoHint (CAN / 200 Hz Phone IMU / GNSS)
  │
  ▼
[Stage 0] src/ego/ (doppler_ransac.*, ego_motion.*)
  │  Tiered Ego-Motion (VCU Wheel Speed + 0 ms RANSAC + CAN/Phone Gyro) & Grade-Safe ZUPT Lock
  ▼
[Stage 1] src/physics/ (physics_preprocessor.*, multipath_tagger.*)
  │  Range-CFAR/Azimuth Excess SNR, Z-Trust, FFT-Leakage Static Veto & 6 Non-Destructive Multipath Flags
  ├──────────────────────────────────────────────────────────────┐
  ▼                                                              ▼
[Stage 2A] src/grid/ (occupancy_grid.*, static_tracker.*)  [Stage 2B] src/tracking/ (gtrack_manager.*, imm_ekf.*,
  │  7-Ch 2D DOGMa Grid (120x160 @ 0.5m) + Static S10001+     │           polar_dbscan.*, static_arbitration.*)
  │  & Perpendicular Zero-Doppler VRU Cross-Cell Promotion ──►│  Direct Polar Mahalanobis Allocation -> 6D CV/CA
  ▼                                                           │  IMM-EKF -> 2D Polar DBSCAN Birth -> Static Arbitration
[Stage 2A-2] src/scene/ (connected_components.*, structure_classifier.*, road_corridor.*)
  │  5-Class Mask-First Scene Classifier (BUILDING, WALL, FOLIAGE_CURB, POLE_EXEMPT, ROAD_OBJECT)
  │  & Curved BEV Zone Prior (DRIVABLE_ROAD / ROAD_BOUNDARY / BEYOND_STRUCTURE)
  └──────────────────────────────┬───────────────────────────────┘
                                 ▼
[Stage 2D] src/scene/track_promoter.*
  │  Dynamic-First OBB Exclusion, Semantic Enrichment (VEHICLE/VRU/PARKED_VEHICLE/POLE/WALL_BARRIER),
  │  Curved ADAS Zone Tagging ([PATH], [ADJ]), & P20001+ Promotion
  ▼
[Stage 2C] src/scene/road_corridor.* -> compute_drivable_freespace()
     Obstacle-Carved & Horizon-Limited 20 Hz Drivable Free-Space Corridor
```

---

## 3. Directory & 1:1 C++ ↔ Python Navigation Map

| Stage | C++17 File(s) | Python Mirror (`tools/radar_perception_core/`) | Purpose |
| :--- | :--- | :--- | :--- |
| **Tuning** | [`include/tuning_params.hpp`](include/tuning_params.hpp) | `tuning.py` | **Single source of truth** for all compile-time `constexpr` tuning parameters & ranges |
| **C ABI** | [`include/rpc_types.h`](include/rpc_types.h), [`include/rpc_api.h`](include/rpc_api.h), [`src/rpc_api.cpp`](src/rpc_api.cpp) | `native_engine.py`, `data_models.py` | Stable C ABI structs, ID namespaces (`D1..`, `S10001+`, `P20001+`), opaque handle API |
| **JNI** | [`jni/jni_bridge.cpp`](jni/jni_bridge.cpp) | — | Android NDK JNI bridge (`RadarPerceptionNative`) with heap scratch box |
| **Facade** | [`src/engine.hpp`](src/engine.hpp), [`src/engine.cpp`](src/engine.cpp) | `engine.py` | Top-level orchestrator (`RadarPerceptionEngine`) |
| **Profile** | [`src/profile/sensor_profile.hpp`](src/profile/sensor_profile.hpp), [`src/profile/sensor_profile.cpp`](src/profile/sensor_profile.cpp) | `profile.py` | Calibrated AWR1843 gain LUT, CFAR Excess SNR, Z-trust & polar variances |
| **Math** | [`src/math/matrix_ops.hpp`](src/math/matrix_ops.hpp), [`src/math/scalar_utils.hpp`](src/math/scalar_utils.hpp) | NumPy helpers | Zero-alloc fixed 3x3/6x6 linear algebra, SE(2) warp, C1 road curve, `rint_to_int` |
| **Stage 0** | [`src/ego/doppler_ransac.hpp`](src/ego/doppler_ransac.hpp), [`src/ego/doppler_ransac.cpp`](src/ego/doppler_ransac.cpp) | `ego/doppler_ransac.py` | Deterministic 2-point Doppler RANSAC ego-velocity solver |
| **Stage 0** | [`src/ego/ego_motion.hpp`](src/ego/ego_motion.hpp), [`src/ego/ego_motion.cpp`](src/ego/ego_motion.cpp) | `ego/ego_motion.py` | Tiered CAN/IMU/RANSAC fusion, stuck-CAN watchdogs & Grade-Safe ZUPT |
| **Stage 1** | [`src/physics/multipath_tagger.hpp`](src/physics/multipath_tagger.hpp), [`src/physics/multipath_tagger.cpp`](src/physics/multipath_tagger.cpp) | `physics/multipath_tagger.py` | 6 non-destructive multipath & BPM/wall-bounce detectors |
| **Stage 1** | [`src/physics/physics_preprocessor.hpp`](src/physics/physics_preprocessor.hpp), [`src/physics/physics_preprocessor.cpp`](src/physics/physics_preprocessor.cpp) | `physics/physics_preprocessor.py` | Excess SNR, lever-arm `world_vr`, motion gates & FFT-leakage static veto |
| **Stage 2A** | [`src/grid/grid_constants.hpp`](src/grid/grid_constants.hpp), [`src/grid/occupancy_grid.hpp`](src/grid/occupancy_grid.hpp), [`src/grid/occupancy_grid.cpp`](src/grid/occupancy_grid.cpp) | `grid/occupancy_grid.py` | 7-channel 2D DOGMa occupancy grid, ego warp & dynamic carve-out |
| **Stage 2A** | [`src/grid/static_tracker.hpp`](src/grid/static_tracker.hpp), [`src/grid/static_tracker.cpp`](src/grid/static_tracker.cpp) | `grid/static_tracker.py` | Static obstacle CCL, guardrails, `S10001+` tracking & VRU cross-cell promotion |
| **Stage 2A-2** | [`src/scene/connected_components.hpp`](src/scene/connected_components.hpp), [`src/scene/connected_components.cpp`](src/scene/connected_components.cpp) | `scene/connected_components.py` | Shared BFS `extract_ccl`, 2x2 PCA, shadow & OBB geometry |
| **Stage 2A-2** | [`src/scene/structure_classifier.hpp`](src/scene/structure_classifier.hpp), [`src/scene/structure_classifier.cpp`](src/scene/structure_classifier.cpp) | `scene/structure_classifier.py` | 5-class mask-first classifier, pole rescue & persistent `W*/B*/F*` IDs |
| **Stage 2C** | [`src/scene/road_corridor.hpp`](src/scene/road_corridor.hpp), [`src/scene/road_corridor.cpp`](src/scene/road_corridor.cpp) | `scene/road_corridor.py` | Curved centerline, ray-cast corridor, zone grid & obstacle-carved free-space |
| **Stage 2D** | [`src/scene/track_promoter.hpp`](src/scene/track_promoter.hpp), [`src/scene/track_promoter.cpp`](src/scene/track_promoter.cpp) | `scene/track_promoter.py` | Dynamic-first OBB exclusion, semantic enrichment, ADAS zones & `P20001+` promotion |
| **Stage 2B** | [`src/tracking/polar_dbscan.hpp`](src/tracking/polar_dbscan.hpp), [`src/tracking/polar_dbscan.cpp`](src/tracking/polar_dbscan.cpp) | `tracking/polar_dbscan.py` | 2D elliptical polar+Doppler range-adaptive DBSCAN |
| **Stage 2B** | [`src/tracking/imm_ekf.hpp`](src/tracking/imm_ekf.hpp), [`src/tracking/imm_ekf.cpp`](src/tracking/imm_ekf.cpp) | `tracking/imm_ekf.py` | 6D 2-model CV/CA IMM-EKF + Joseph-form polar update (`double` precision) |
| **Stage 2B** | [`src/tracking/static_arbitration.hpp`](src/tracking/static_arbitration.hpp), [`src/tracking/static_arbitration.cpp`](src/tracking/static_arbitration.cpp) | `tracking/static_arbitration.py` | DOGMa static-vs-dynamic birth gate & Stage 6B dominance pruner |
| **Stage 2B** | [`src/tracking/gtrack_manager.hpp`](src/tracking/gtrack_manager.hpp), [`src/tracking/gtrack_manager.cpp`](src/tracking/gtrack_manager.cpp) | `tracking/gtrack_manager.py` | 64-slot GTRACK allocation, sidelobe kill, lifecycle & duplicate merge |

---

## 4. How This Core Excels Over the Old Onboard TI TLV3 Tracker

| Capability | Old Onboard TI MRR120 TLV3 Firmware | RoadSense C++17 Native Core |
| :--- | :--- | :--- |
| **Point Association** | Clustered *before* tracking; 1-pt far cars dropped and re-spawned. | **Direct polar Mahalanobis allocation before DBSCAN** retains far cars continuously. |
| **Clustering Space** | 3D Cartesian DBSCAN (noisy Z caused ~20–28% cluster shatter; 80-pt cap). | **2D polar + Doppler elliptical DBSCAN** (`polar_dbscan.cpp`) — zero Z shatter, up to `1024` pts. |
| **Motion Model** | Single-model tracker with Cartesian `float32` approximations. | **6D 2-model CV/CA IMM-EKF** (`imm_ekf.cpp`) in `double` precision with Joseph-form updates. |
| **Ego-Motion** | Blindly trusted lagged TLV5 CAN speed/yaw; drifted at stops. | **Tiered fusion** (VCU + 0 ms RANSAC + watchdogs) + **Grade-Safe ZUPT** (`0.00 m` grid drift). |
| **Multipath** | Destructive sidelobe pruning deleted real side-by-side vehicles. | **6 non-destructive flags** (`multipath_tagger.cpp`) with asymmetric dSNR & BPM/wall-bounce rules. |
| **Static World & VRUs** | Stateless; overhead gantries triggered false braking; blind to `vr ~ 0` VRUs. | **7-ch DOGMa grid** + Z-trust gantry suppression + **cross-cell VRU promotion** (`static_tracker.cpp`). |
| **Output Richness** | `(tid, x, y, vx, vy)` only. | Tracks + covariance + class + semantic source + ADAS zone + 64 structures + 60-bin corridor + occupancy grid. |

---

## 5. How to Tune Parameters Safely (`include/tuning_params.hpp`)

1. Open [`include/tuning_params.hpp`](include/tuning_params.hpp). Every field belongs to a subsystem struct (`kTuning.ego`, `kTuning.physics`, `kTuning.grid`, `kTuning.scene`, `kTuning.dbscan`, `kTuning.imm`, `kTuning.gtrack`, `kTuning.promoter`, `kTuning.arbitration`) with an inline comment explaining its unit, effect, and `[range: ...]` / `[clamp: ...]`.
2. Because `kTuning` is `inline constexpr`, edits compile directly into immediate constants with **zero runtime lookup overhead**.
3. Empirical sensor hardware constants (antenna gain LUT, CFAR reference, elevation sigmas) stay in `SensorProfile::make_default_raw()` inside [`src/profile/sensor_profile.cpp`](src/profile/sensor_profile.cpp) and can be overridden at runtime via `RpcProfile`.
4. After changing a parameter, rebuild the PC DLL and run parity/unit tests (keep Python [`tuning.py`](../../../../tools/radar_perception_core/tuning.py) in sync).

---

## 6. Build & Verification Commands

```powershell
# 1. Build the PC C++17 shared library (tools/radar_perception_core/bin/radar_perception.dll)
conda run -n roadsense-mcap python tools/radar_perception_core/build_native.py

# 2. Verify 100% numerical parity on a real recorded session (native backend)
conda run -n roadsense-mcap python tools/radar_perception_core/verify_refactor_parity.py `
  --session "D:\Work\Android_logs\DECEMBER\session_20261210_150621" `
  --backend native `
  --compare <baseline_native.json.gz>

# 3. Run all Python & native C++ unit/parity tests
conda run -n roadsense-mcap python -m unittest discover -s tools/radar_perception_core/tests -v
```
