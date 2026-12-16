# Walkthrough #134: Shared C++17 Real-Time Radar Perception Core (PC `ctypes` + Android NDK JNI)

> **Plan Implemented:** [134_plan_shared_cpp17_perception_core_android_ndk_and_python.md](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/134_plan_shared_cpp17_perception_core_android_ndk_and_python.md)  
> **Status:** Milestones 34A (PC Native Core + Python Parity) & 34B (Android NDK JNI + Live Cockpit) Complete — Ready for On-Device Build & Drive Test  

---

## 1. Modular Shared C++17 Core Architecture (Firmware-Liftable Separation of Concerns)

All perception algorithms now live in a single dependency-free C++17 source tree under `app/src/main/cpp/radar_perception_core/`, split into small, focused modules so an embedded firmware team can lift individual blocks (`matrix_ops.hpp`, `doppler_ransac.*`, `multipath_tagger.*`, `polar_dbscan.*`, `imm_ekf.*`) directly onto an onboard AWR1843 DSP/MCU:

```text
app/src/main/cpp/radar_perception_core/
├── CMakeLists.txt                   # Dual-target: Windows standalone DLL + Android NDK .so (-O3 -fno-fast-math)
├── include/
│   ├── rpc_types.h                  # Flat C ABI POD structs & constants (1:1 mirror of data_models.py)
│   └── rpc_api.h                    # Opaque extern "C" handle API (ABI v13400)
├── src/
│   ├── math/
│   │   ├── scalar_utils.hpp         # wrap_angle, sigmoid, rint, warp_xy_forward, NaN helpers
│   │   └── matrix_ops.hpp           # Zero-alloc unrolled 3x3 & 6x6 EKF linear algebra
│   ├── profile/
│   │   ├── sensor_profile.hpp/.cpp  # AWR1843 Excess-SNR LUT, z_trust & polar variance evaluators
│   ├── ego/
│   │   ├── doppler_ransac.hpp/.cpp  # Deterministic 2-point Doppler RANSAC + Tikhonov 2x2 LS
│   │   └── ego_motion.hpp/.cpp      # Stage 0: 4-tier ego kinematics + CAN watchdogs + ZUPT lock
│   ├── physics/
│   │   ├── multipath_tagger.hpp/.cpp      # Stage 1B: 6 geometric multipath/BPM/wall-bounce taggers
│   │   └── physics_preprocessor.hpp/.cpp  # Stage 1A: world_vr, motion class & static/zone/cluster vetoes
│   ├── grid/
│   │   ├── grid_constants.hpp       # 160x120 @ 0.5m grid coordinate transforms
│   │   └── occupancy_grid.hpp/.cpp  # Stage 2A: Double-buffered 7x19,200 DOGMa grid, warp & S10001+ tracks
│   ├── scene/
│   │   ├── connected_components.hpp/.cpp  # Zero-alloc flat-queue BFS CCL + closed-form 2x2 PCA
│   │   ├── structure_classifier.hpp/.cpp  # Stage 2A-2a: Disjoint BUILDING/WALL/POLE_EXEMPT/HARD_GUARD + B*/W* IDs
│   │   └── road_corridor.hpp/.cpp         # Stage 2A-2b: Curved centerline, ray-cast corridor & 2D zone grid
│   ├── tracking/
│   │   ├── polar_dbscan.hpp/.cpp    # Stage 2B-1: Sensor-native 2D Polar+Doppler DBSCAN
│   │   ├── imm_ekf.hpp/.cpp         # Stage 2B-2: Single-slot 6D 2-Model CV/CA IMM-EKF (Joseph form)
│   │   └── gtrack_manager.hpp/.cpp  # Stage 2B-3: 64-slot GTRACK allocation, lifecycle & sidelobe/birth gates
│   ├── engine.hpp / engine.cpp      # Thin Stage 0->2B orchestrator + cross-path mutual exclusion
│   └── rpc_api.cpp                  # extern "C" ABI bindings
└── jni/
    └── jni_bridge.cpp               # Zero-GC Android JNI bridge (tracks + sparse DOGMa cells + smooth corridor)
```

---

## 2. Milestone 34A: PC Standalone DLL, Python `ctypes` Wrapper & Verification

### Files Added / Updated
- **Python Build Helper (no `.ps1` ExecutionPolicy block):** [build_native.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/build_native.py) — builds standalone `tools/radar_perception_core/bin/radar_perception.dll` (`405 KB`, statically linked against MinGW `libstdc++/libgcc/libwinpthread` so it depends only on `KERNEL32.dll` + Windows UCRT).
- **Zero-Copy Python `ctypes` Facade:** [native_engine.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/native_engine.py) (`NativeRadarPerceptionEngine` drop-in replacement for `RadarPerceptionEngine`).
- **Benchmark CLI `--backend {auto,native,python}`:** [replay_benchmark.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/replay_benchmark.py) — defaults to `auto` (uses C++17 DLL when built, automatically falls back to Python otherwise).
- **Parity Test Suite:** [test_native_parity.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tests/test_native_parity.py) + `.gitignore` entries for `tools/radar_perception_core/bin/` & `build_native/`.

### Verification Results (PC)
- **Unit & Parity Suite (`27/27 tests OK` in `3.73s`):**
  - `500`-frame real-log parity (`session_20261209_172815`): `max|dvy| = 0.00000 m/s`, `motion_class` agreement **`99.92%`**, `scene_zone` agreement **`99.28%`**, `Py = 3.296 ms` vs `C++ = 0.175 ms` (**`18.9×` faster**).
- **Full `28,176`-Frame Apples-to-Apples Scorecard (`session_20261209_172815` with direct VCU wheel speed):**

| Metric | Python Baseline (`bench_20261209_172815.json`) | C++17 Native (`radar_perception.dll`) | Delta |
|---|---:|---:|---:|
| **Standstill Stationary Trks/Fr** | `2.391` | `2.371` | `-0.020` |
| **Vision Recall Overall (%)** | `63.40%` | `63.15%` | `-0.25%` |
| **Vision Recall Moving (%)** | `65.79%` | `65.56%` | `-0.23%` |
| **Vision Recall Stationary (%)** | `49.74%` | `49.41%` | `-0.33%` |
| **Vision Recall 0–20m (%)** | `68.07%` | `67.75%` | `-0.32%` |
| **Vision Recall 20–40m (%)** | `50.37%` | `50.31%` | `-0.06%` |
| **Vision Recall 40–70m (%)** | **`53.84%`** | **`53.84%`** | **`0.00%`** |
| **In-FOV Unmatched FP (%)** | `75.68%` | **`75.59%`** | `-0.09%` |
| **Median Lifespan (frames)** | **`9.0`** | **`9.0`** | **`0.0`** |
| **Longitudinal MAE ≤35m (m)** | `1.814 m` | `1.815 m` | `+0.001 m` |
| **Lateral MAE ≤35m (m)** | **`0.750 m`** | **`0.750 m`** | **`0.000 m`** |
| **Tracker Latency P50** | `8.857 ms` | **`0.29 ms`** *(unloaded)* / `0.53 ms` *(under CPU load)* | **30.5× faster** |
| **Tracker Latency P95** | `15.289 ms` | **`0.38 ms`** *(unloaded)* / `0.82 ms` *(under CPU load)* | **40.2× faster** |

---

## 3. Milestone 34B: Android NDK JNI, Isolated Worker & Shared 3D BEV Controls

### Files Added / Updated
- **NDK & CMake Wiring:** [build.gradle.kts](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/build.gradle.kts) (`arm64-v8a` + `armeabi-v7a`, `-std=c++17 -O3 -fno-fast-math`). Verified installed SDK NDK `30.0.16248370` + CMake `4.1.2` / `3.22.1`.
- **Bundled Sensor Profile:** [radar_sensor_profile.json](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/assets/radar_sensor_profile.json) (copied from Phase 1 calibrated baseline).
- **Android Perception Package (`app/src/main/java/com/bajajauto/roadsense/perception/`):**
  - [TrackerSourceMode.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/perception/TrackerSourceMode.kt) — `ONBOARD` / `CUSTOM` / `DUAL` enum.
  - [CustomPerceptionSnapshot.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/perception/CustomPerceptionSnapshot.kt) — immutable frame output (`tracks`, sparse occupied DOGMa cells, smooth 60-bin road corridor, `procTimeUs`, ego state).
  - [RadarSensorProfileLoader.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/perception/RadarSensorProfileLoader.kt) — parses bundled JSON with exact Phase 1 safety clamps.
  - [RadarPerceptionNative.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/perception/RadarPerceptionNative.kt) — zero-GC JNI binding with graceful JVM fallback.
  - [RadarPerceptionWorker.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/perception/RadarPerceptionWorker.kt) — dedicated `RoadSense-PerceptionThread` (`THREAD_PRIORITY_DEFAULT`, single-slot lock-free conflation) completely isolated from USB `URGENT_AUDIO` and `radar_frames.bin` disk writes.
- **ViewModel & Shared OpenGL ES 3.0 BEV Integration:**
  - [DebugToggles.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/DebugToggles.kt), [RadarViewModel.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/RadarViewModel.kt), [RadarGlBevView.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/gl/RadarGlBevView.kt), [RadarGlBevRenderer.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/gl/RadarGlBevRenderer.kt), [BevGlVertexPacker.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/gl/BevGlVertexPacker.kt).
  - **Live GUI Controls across ALL 3D BEV Hosts** ([RadarBevPlot.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/RadarBevPlot.kt), [FullscreenRadarBevPreview.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/FullscreenRadarBevPreview.kt), [FullscreenSbsPreview.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/FullscreenSbsPreview.kt)):
    - **`Src:Onb` / `Src:Cust 0.Xms` / `Src:Dual 0.Xms`** chip — cycles Onboard TLV3, Custom C++17 (`D*` cyan dynamic + `S*` amber static), and Dual side-by-side overlay while displaying live native frame execution time directly in the UI.
    - **`DOGMa ON/OFF`** chip — toggles live translucent occupied DOGMa cells (crimson walls, violet buildings, emerald foliage, sky-blue overhead, amber static objects) + smooth average-width road corridor ribbon in both 2D and 3D OpenGL ES 3.0 views.
- **Sacred Logging Guarantee:** `radar_raw_stream.bin` and `radar_frames.bin` remain 100% raw untouched TI packets in all display modes.

### Verification Results (Android)
- **NDK C++17 Native Build (`:app:externalNativeBuildDebug`):**
  - `:app:buildCMakeDebug[arm64-v8a]` — **PASSED** (0 errors, 0 warnings).
  - `:app:buildCMakeDebug[armeabi-v7a]` — **PASSED** (0 errors, 0 warnings).
- **Android JVM Unit Tests (`./gradlew testDebugUnitTest --no-daemon`):**
  - **BUILD SUCCESSFUL in 22s**, including new [RadarPerceptionProfileAndModeTest.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/perception/RadarPerceptionProfileAndModeTest.kt).

---

## 4. Next Steps (Manual On-Device Build & Drive Test)

1. Build and install the Debug APK from Android Studio (Gradle Sync will automatically pick up `app/src/main/cpp/radar_perception_core/CMakeLists.txt`).
2. Connect the AWR1843BOOST and tap **`Src:Onb`** → **`Src:Cust`** / **`Src:Dual`** + **`DOGMa ON`** inside the Radar tab, Fullscreen Radar, or SBS view to verify live custom tracking latency (`Src:Cust X.Xms` directly on screen) and 0 dropped UART frames.
3. For fast PC MCAP regeneration anytime, run:
   ```powershell
   conda run -n roadsense-mcap python -m tools.radar_perception_core.replay_benchmark --session logs/session_20261209_172815 --vision-json tools/vision/output/json/session_20261209_172815_vision_tracks.json --source-mcap tools/vision/output/mcap/session_20261209_172815_with_vision.mcap --export-mcap reports/phase2_benchmarks/session_20261209_172815_dual_tracker.mcap --backend native
   ```
   *(If you ever edit any C++ file, rebuild the Windows DLL via `conda run -n roadsense-mcap python tools/radar_perception_core/build_native.py`.)*
