# Plan #134: Shared C++17 Real-Time Radar Perception Core (PC Python `ctypes` + Android NDK JNI)

> **Plan ID:** `134` (Phase 2D / Phase 3 Bridge)  
> **Folder:** `intel/Implementations/07_PERCEPTION_AND_VALIDATION/`  
> **Status:** Draft — Awaiting User Review & Approval  
> **Depends On:** Phase 2 (`132`), Phase 2B (`132B`), Phase 2C Part 1 (`132C`, commit `70d3279`)  

---

## 1. Goal Description & 3-Tier Tracker Strategy

Our Phase 2 Python perception engine (`tools/radar_perception_core/`) now achieves clean dual-path separation (GTRACK 6D IMM dynamic tracks + 2D DOGMa evidential static occupancy grid + Road Corridor + tightened `POLE_EXEMPT` structural priors), validated visually in Foxglove on `session_20261209_172815`.

However, empirical 1,500-frame profiling on `session_20261209_172815` revealed a pure-Python latency of **`12.06 ms/frame` (`~83 fr/s` pure tracker; `4–5 min` per 28,176-frame MCAP replay)** — driven by Python loops and per-frame NumPy allocations:

| Pipeline Stage | Python Mean Latency | Share | Primary Bottleneck |
|---|---:|---:|---|
| Stage 0: `EgoMotionEstimator` | `0.888 ms` | 7.4% | Per-frame RANSAC Python loops |
| Stage 1: `PointPhysicsPreprocessor` | `1.578 ms` | 13.1% | Multipath loops + LUT lookups |
| Stage 2A: `StaticOccupancyGrid` Core | `2.845 ms` | 23.6% | `np.meshgrid` + bilinear warp allocations |
| Stage 2A-2: `SceneStructureAnalyzer` | `5.501 ms` | **45.6%** | 4 Python `deque` BFS CCL passes over `160×120` grid |
| Stage 2B: `GtrackDynamicTracker` | `1.248 ms` | 10.3% | Python EKF/IMM & Polar DBSCAN loops |
| **Total Pure Tracker** | **`12.060 ms`** | **100%** | **Target in C++17: `< 0.4 ms` PC / `< 1.5 ms` Android** |

To solve PC replay speed **and** real-time 20 Hz on-phone verification simultaneously with **zero behavioral drift**, we adopt a **Single-Core, 3-Tier Strategy**:

1. **Tier 1 — High-Performance PC Reference & ML Auto-Labeling Teacher (Milestone 34A):**
   - Compiles a shared, dependency-free **C++17 core** into `radar_perception.dll` (via MinGW `g++` + `CMake`).
   - Loaded directly inside Python via `ctypes` (`NativeRadarPerceptionEngine`), accelerating 28k-frame replay from **~4–5 minutes to ~10–20 seconds** (`1,500–3,000+ fr/s` pure tracker) while preserving 100% parity with the Python reference.
2. **Tier 2 — Real-Time 20 Hz Android Cockpit Verification (Milestone 34B):**
   - Compiles the **exact same C++17 source files** via Android NDK into `libradar_perception.so` (`arm64-v8a`, `armeabi-v7a`) behind a thin zero-GC JNI bridge (`jni_bridge.cpp` + `RadarPerceptionNative.kt`).
   - Runs live at 20 Hz (`50 ms` budget, `< 1.5 ms` actual execution, `~1.26 MB` fixed RAM, **zero per-frame heap/GC allocations**) with an in-cockpit `ONBOARD` / `CUSTOM` / `DUAL` toggle in OpenGL ES 3.0 BEV (`RadarGlBevRenderer`) and Camera AR overlay.
3. **Tier 3 — Stripped-Down Onboard AWR1843 DSP/MCU Variant (Deferred / Out of Scope):**
   - Handed off later to a dedicated firmware team once our Tier 1/2 algorithms mature. Because the AWR1843 has only `2,048 KB` total on-chip SRAM (whereas our full `160×120` DOGMa grid consumes `~1.26 MB`), Tier 3 will adopt distilled learnings (1D road boundary corridor, `z_sign` fix, 8-antenna azimuth FFT windowing, and improved static-vs-dynamic gating) rather than porting the full 2D grid.

```mermaid
flowchart LR
    Core["Shared Pure C++17 Core\napp/src/main/cpp/radar_perception_core/\n(Flat extern 'C' ABI · Zero Heap/Frame)"]
    
    Core -->|"MinGW g++ / CMake (Ready Today)"| WinDLL["radar_perception.dll\n(Windows x86_64)"]
    WinDLL -->|"ctypes zero-copy pointers"| PyWrap["tools/radar_perception_core/\nnative_engine.py"]
    PyWrap -->|"1,500–3,000+ fr/s"| PCReplay["replay_benchmark.py\n& Future ML Auto-Labeler"]

    Core -->|"Android NDK / CMake"| SoLib["libradar_perception.so\n(arm64-v8a / armeabi-v7a)"]
    SoLib -->|"jni_bridge.cpp (<10 µs)"| KtWrap["RadarPerceptionNative.kt\n+ RadarPerceptionWorker"]
    KtWrap -->|"<1.5 ms @ 20 Hz"| Cockpit["RadarGlBevRenderer\n(ONBOARD / CUSTOM / DUAL)"]
```

---

## 2. User Review Required

> [!IMPORTANT]
> **Local Toolchain Audit — One-Time Android SDK Prerequisite:**
> - **PC Build (Milestone 34A) is READY RIGHT NOW:** Verified `g++ 16.1.0` (MinGW-W64 x86_64) and `cmake 4.3.3` are already installed on `PATH`. We can build `radar_perception.dll`, verify parity against Python, and unlock fast MCAP replays immediately.
> - **Android NDK Build (Milestone 34B) Needs SDK Tools:** Verified `C:\Users\rakadu1.AHEAD\AppData\Local\Android\Sdk\ndk` and `...\cmake` are **not yet installed**. Before building the Android APK with JNI, please install two packages in **Android Studio → Settings → Languages & Frameworks → Android SDK → SDK Tools**:
>   1. **NDK (Side by side)** (e.g., `27.x` or latest stable)
>   2. **CMake** (e.g., `3.22.1+`)

> [!WARNING]
> **Bug #29 Exynos UART Starvation Guardrail (Mandatory Thread Isolation):**
> On Samsung Exynos hardware (`SM-M215F` / `SM-M325F`), the 3.125 Mbps USB UART reader runs at `Process.THREAD_PRIORITY_URGENT_AUDIO` and `ImuManager` runs at `THREAD_PRIORITY_URGENT_DISPLAY`.
> - The custom C++17 tracker will **NEVER** execute on the USB IO thread or block `RadarProcessingWorker`'s `sessionRecorder.writeFrame(...)` disk write path.
> - Instead, `RadarPerceptionWorker` will run on a dedicated conflated background thread (`RoadSense-PerceptionThread`, `Process.THREAD_PRIORITY_DEFAULT`), consuming decoded `RadarFrame` snapshots asynchronously with pre-allocated primitive buffers (`0 B` GC allocation per frame).

> [!NOTE]
> **Deterministic IEEE Floating-Point Discipline (`-O3 -fno-fast-math`):**
> Because `RoadCorridorState` and `EgoHint` rely on `NaN` sentinel values (e.g., `NaN` for open road boundaries or absent CAN speed) and exact `std::isnan` checks, both PC and Android CMake targets will compile with `-O3 -fno-fast-math` (never `-ffast-math`). This guarantees safe `NaN` handling and bit-reproducible parity between Windows x86_64 and Android ARM64.

---

## 3. Open Questions

1. **Staged Rollout Order:** Should we begin **Milestone 34A** (Shared C++17 core + Windows `radar_perception.dll` + Python `ctypes` parity + fast MCAP replay) right away while you install NDK & CMake in Android Studio, and then follow immediately with **Milestone 34B** (Android JNI + live cockpit toggle)? *(Recommended: Yes — delivers 15–20× faster MCAP replays and full C++ parity verification immediately.)*
2. **Live Cockpit Visualization Mode:** For the Android OpenGL ES 3.0 BEV (`RadarGlBevRenderer`), should we add a 3-way pill **`ONBOARD` / `CUSTOM` / `DUAL`** (where `DUAL` overlays Custom cyan/amber tracks alongside Onboard tracks for live visual comparison), plus an optional **`DOGMa`** toggle to display occupied grid cells and the smooth road corridor? *(Recommended: Yes.)*
3. **Live Recording Policy:** During live drives with `CUSTOM` active on the phone, should `radar_frames.bin` stay **100% raw untouched TI packets** (keeping offline PC replay bit-identical to hardware) and run the custom tracker strictly for live display/telemetry initially? *(Recommended: Yes — avoids bloating or breaking existing MCAP tooling; optional live sidecar logging can be added later if needed.)*
4. **Calibrated Profile Bundling:** Should we bundle a copy of `tools/radar_characterization/output/radar_sensor_profile.json` into `app/src/main/assets/radar_sensor_profile.json` so Android loads the exact same `z_sign`, SNR slope, and antenna gain LUT as PC? *(Recommended: Yes.)*

---

## 4. Proposed Changes

### Milestone 34A: Shared C++17 Core + Windows DLL + Python `ctypes` Parity

#### 4.1 Pure C++17 Perception Core (`app/src/main/cpp/radar_perception_core/`)

All core files use **standard C++17 only** (zero Android, JNI, Eigen, OpenCV, or Python dependencies) and allocate all grids, scratch queues, and track pools **once inside `RpcEngine` construction** (~1.35 MB total fixed footprint, zero heap allocations in `rpc_engine_process_frame`).

| New File | Python 1:1 Mirror | Key C++17 Optimizations |
|---|---|---|
| `include/rpc_types.h` | `data_models.py` | Flat POD structs (`RpcProfile`, `RpcEgoHint`, `RpcEgoState`, `RpcTrackOutput`, `RpcSceneStructure`, `RpcRoadCorridor`, `RpcFrameOutput`) + enum constants (`MOTION_*`, `MULTIPATH_*`, `CLUTTER_*`, `ZONE_*`, `TRACK_STATE_*`). |
| `include/rpc_api.h` | `engine.py` | Opaque `RpcEngine*` handle with flat `extern "C"` ABI: `rpc_engine_create`, `rpc_engine_destroy`, `rpc_engine_reset`, `rpc_engine_process_frame`. |
| `src/ego_motion.cpp` | `ego_motion.py` | 4-tier ego kinematics (`wheel_speed` → `can_speed` → `imu_ransac` → `pure_radar` + ZUPT lock), fixed-seed deterministic RANSAC for cross-platform reproducibility. |
| `src/physics_preprocessor.cpp` | `physics_preprocessor.py` | `z_sign` normalization, linear LUT interpolation for `excess_snr_db`, `world_vr`, `z_trust`, and all 6 geometric multipath taggers (`SIDELOBE`..`PARALLEL_WALL_BOUNCE`). |
| `src/occupancy_grid.cpp` | `occupancy_grid.py` | Double-buffered `160×120` SoA arrays (`log_odds`, `snr_mean`, `snr_m2`, `count`, `age`, `z_mean`, `cell_class`, `zone_grid`); direct bilinear ego-warp loop (zero `meshgrid` allocs); static `S10001+` extraction & promotion hook. |
| `src/road_corridor.cpp` | `road_corridor.py` | Pre-allocated flat `int32_t bfs_queue[19200]` for all CCL passes (eliminates the `5.50 ms` Python BFS bottleneck → `< 0.15 ms`!); closed-form 2×2 PCA eigen-decomposition; disjoint mask-first `BUILDING`/`WALL`/`HARD_GUARD`/`POLE_EXEMPT` (including Plan 132C Part 1 tightened rescue filters); persistent IDs (`B1..`, `W1..`); symmetric average-width corridor (`[-10,-2]` / `[+2,+10]`). |
| `src/polar_dbscan.cpp` | `polar_dbscan.py` | Flat-array Polar 2D DBSCAN over up to `MAX_POINTS = 1024` unassigned dynamic points. |
| `src/gtrack_dynamic_tracker.cpp` | `gtrack_dynamic_tracker.py` | Fixed-capacity pool (`MAX_TRACKS = 64`), 6D 2-Model IMM-EKF (CV + CA) with unrolled 2×2/3×3/6×6 matrix ops, Mahalanobis gating, Bayesian existence probability, road-corridor suppression, and `S*` under `D*` cross-path mutual exclusion. |
| `src/engine.cpp` & `src/rpc_api.cpp` | `engine.py` | Full Stage 0 → 1 → 2A → 2A-2 → 2B orchestration + `steady_clock` timing + C ABI entrypoints. |
| `CMakeLists.txt` | — | Dual-target CMake: compiles `radar_perception.dll` on Windows (MinGW/MSVC) and `libradar_perception.so` (with `jni/jni_bridge.cpp` + `log`) when `ANDROID` is set. Always uses `-O3 -fno-fast-math -Wall -Wextra`. |

#### 4.2 Python `ctypes` Bridge & Fast MCAP Replay (`tools/radar_perception_core/`)

- **`[NEW]` `tools/radar_perception_core/build_native.ps1`**: Compiles `app/src/main/cpp/radar_perception_core/` using `cmake` + MinGW `g++` into `tools/radar_perception_core/bin/radar_perception.dll` (add `tools/radar_perception_core/bin/` to `.gitignore` so binaries are never committed).
- **`[NEW]` `tools/radar_perception_core/native_engine.py`**: Implements `NativeRadarPerceptionEngine` with the exact same `.process_frame(...) -> PerceptionFrameResult` and `.reset()` signature as `RadarPerceptionEngine`. Uses pre-allocated contiguous `np.float32`/`np.uint8`/`np.int32` output buffers passed directly via `ctypes` pointers (zero per-frame array copies).
- **`[MODIFY]` `tools/radar_perception_core/replay_benchmark.py`**:
  - Add `--backend {auto,native,python}` CLI flag (`auto` uses `NativeRadarPerceptionEngine` when `radar_perception.dll` exists, cleanly falling back to Python otherwise).
  - Add optional `--grid-stride N` (default `1`, e.g., `2` for 10 Hz occupancy-grid MCAP serialization while still running the tracker at full 20 Hz) to prevent Protobuf grid-encoding from becoming the new bottleneck once tracker execution drops below `0.5 ms/frame`.
- **`[NEW]` `tools/radar_perception_core/tests/test_native_parity.py`**: Automated parity test suite comparing Python vs. C++17 across all 22 synthetic unit scenarios + a 1,500-frame slice of `session_20261209_172815`.

---

### Milestone 34B: Android NDK JNI & Live Cockpit Integration

#### 4.3 Android NDK Build & JNI Layer (`app/`)

- **`[MODIFY]` `app/build.gradle.kts`**:
  - Add `externalNativeBuild { cmake { path = file("src/main/cpp/radar_perception_core/CMakeLists.txt") } }`.
  - Under `defaultConfig`, add `ndk { abiFilters += listOf("arm64-v8a", "armeabi-v7a") }` and `externalNativeBuild { cmake { cppFlags += listOf("-std=c++17", "-O3", "-fno-fast-math") } }`.
- **`[NEW]` `app/src/main/cpp/radar_perception_core/jni/jni_bridge.cpp`**:
  - Exposes JNI methods for `com.bajajauto.roadsense.perception.RadarPerceptionNative`:
    - `nativeCreate(profileJsonOrFloatArray): Long`
    - `nativeReset(handle: Long)`
    - `nativeDestroy(handle: Long)`
    - `nativeProcessFrame(...)`: reads primitive `jfloatArray` point inputs (`x, y, z, vr, snr`) + scalar `dtS`, `canSpeed`, `canYaw`, `imuYaw`, `gnssSpeed`, and writes packed track structs, occupied cell triplets `(ix, iy, classId, prob)`, and corridor bounds into caller-owned pre-allocated primitive arrays (`GetPrimitiveArrayCritical` — `< 10 µs` overhead, zero Java object allocations).
- **`[NEW]` `app/src/main/assets/radar_sensor_profile.json`**:
  - Bundled calibrated AWR1843 profile copied from `tools/radar_characterization/output/radar_sensor_profile.json`.

#### 4.4 Kotlin Zero-GC Wrapper, Worker & Live Cockpit Toggle (`app/src/main/java/com/bajajauto/roadsense/`)

- **`[NEW]` `perception/TrackerSourceMode.kt`**:
  - `enum class TrackerSourceMode { ONBOARD, CUSTOM, DUAL }`
- **`[NEW]` `perception/RadarPerceptionNative.kt`**:
  - `AutoCloseable` JNI wrapper loading `System.loadLibrary("radar_perception")` with safe `isNativeAvailable` guard (so host JVM unit tests run cleanly without Android `.so`).
  - Owns reusable primitive arrays (`MAX_POINTS = 1024`, `MAX_TRACKS = 64`, `MAX_OCC_CELLS = 4096`) and unpacks native `RpcTrackOutput` directly into existing `RadarTrack` instances (`tid`, `x`, `y`, `vx`, `vy`, `majorSize`, `minorSize`, `orientationDeg`, `state`, `isStationary`, `confidencePct`).
- **`[NEW]` `perception/RadarPerceptionWorker.kt`**:
  - Dedicated conflated single-thread worker (`RoadSense-PerceptionThread`, `Process.THREAD_PRIORITY_DEFAULT`), decoupled from `RadarProcessingWorker` and USB UART `URGENT_AUDIO`.
  - Consumes `(RadarFrame, latestImuYawRadps, latestGnssSpeedMps)`, invokes `RadarPerceptionNative.processFrame(...)`, and publishes an immutable `CustomPerceptionSnapshot` (`tracks`, `occupiedCells`, `roadCorridor`, `egoState`, `procTimeUs`).
- **`[MODIFY]` `ui/RadarViewModel.kt`**:
  - Holds `_trackerSourceMode: MutableStateFlow<TrackerSourceMode>` (default `ONBOARD` until user flips to `CUSTOM` or `DUAL`).
  - Submits decoded `RadarFrame` to `RadarPerceptionWorker` right after `tlvDecoder.decode(lastPacket)` when mode is `CUSTOM` or `DUAL` (zero CPU cost when `ONBOARD` is selected).
  - Routes selected track list to `RadarGlBevRenderer`, `ViewfinderRadarOverlay`, and `RadarVisionFusionEngine` seamlessly.
- **`[MODIFY]` `ui/components/gl/BevPanelSettings.kt` & `RadarGlBevRenderer.kt`**:
  - Add `trackerSourceMode: TrackerSourceMode` and `showCustomDogmaGrid: Boolean` to `BevRenderConfig`.
  - Render Custom Dynamic (`D*`, cyan) & Static (`S*`, amber) tracks, and in `DUAL` mode render Onboard tracks in distinct outline/tint for instant live A/B comparison.
  - Optional `DOGMa` GL layer rendering occupied cells (`occ_prob >= 0.55`) and the smooth average-width road corridor ribbon using a single pre-allocated VBO.

---

## 5. Verification Plan

### Automated Verification — Milestone 34A (PC C++17 & Python Parity)

1. **Clean Native Build:**
   - Run `powershell -ExecutionPolicy Bypass -File tools/radar_perception_core/build_native.ps1` and verify 0 compiler warnings (`-Wall -Wextra`) and valid `radar_perception.dll` export table.
2. **Unit & Real-Log Parity Test Suite:**
   - Run `conda run -n roadsense-mcap python -m unittest discover -s tools/radar_perception_core/tests -v` including `test_native_parity.py`:
     - All 22 synthetic unit scenarios run on both Python and C++17 with identical pass outcomes.
     - 1,500-frame slice of `session_20261209_172815` confirms:
       - Ego kinematics delta `< 1e-3 m/s`, identical `source_tier` & `is_standstill`.
       - Per-point `excess_snr_db` delta `< 1e-3 dB`, `motion_class` & `scene_zone` agreement `>= 99.5%`.
       - Confirmed track count & centroid agreement (`< 0.10 m`), real pole `ID 7082` retained, and tightened `POLE_EXEMPT` filtering preserved.
3. **Full-Session Speed & Scorecard Benchmark:**
   - Run `conda run -n roadsense-mcap python -m tools.radar_perception_core.replay_benchmark --session logs/session_20261209_172815 --backend native`:
     - Verify pure tracker throughput **`>= 1,000 fr/s` (`< 1.0 ms/frame`)** (vs. `83 fr/s` Python baseline — a **>12× speedup**).
     - Verify full MCAP export completes cleanly, opens in Foxglove without indexing errors, and reproduces the verified `bench_20261209_172815.json` scorecard.

### Automated & Manual Verification — Milestone 34B (Android NDK & Cockpit)

1. **JVM Unit Tests:**
   - Run `$env:JAVA_HOME = "C:\Users\rakadu1.AHEAD\Android_Studio\android-studio-quail4-windows\android-studio\jbr"; ./gradlew testDebugUnitTest` covering `RadarPerceptionWorker`, `TrackerSourceMode` routing, and `radar_sensor_profile.json` parsing.
2. **Manual On-Device Verification (Performed by User per Workspace Policy):**
   - Build & install APK from Android Studio after installing NDK + CMake.
   - Connect AWR1843BOOST (or replay live bench stream) and verify:
     - `customProcTimeUs < 1,500 µs` (`< 1.5 ms`) steady at 20 Hz.
     - `totalRadarDroppedFrames == 0` and zero UART `rawByteQueue` watermarks (confirming zero Bug #29 interference).
     - Switching `ONBOARD` ↔ `CUSTOM` ↔ `DUAL` + `DOGMa` overlay works live without UI stutter or GL artifacts.
