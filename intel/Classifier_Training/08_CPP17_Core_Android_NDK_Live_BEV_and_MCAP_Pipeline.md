# C++17 Core, Android NDK Live Execution & MCAP Pipeline — Engineering Deep-Dive

> **Module Scope:** How the exact same C++17 perception algorithm runs at **`0.245 ms/frame`** on PC (`radar_perception.dll`) and in real time on Android ARM (`libradar_perception.so`), without touching raw logs or starving the 3.125 Mbps radar UART thread (`Bug #29`).  
> **Navigation Hub:** [`00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md`](00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md)  
> **Source Files:** `app/src/main/cpp/radar_perception_core/`, `app/src/main/java/com/bajajauto/roadsense/perception/`, `tools/radar_perception_core/`  
> **Last Updated:** 2026-12-19  

---

## 1. Zero-Heap C++17 Design (`~1.35 MB` Fixed Workspace)

Replaying 21,770 frames in Python takes `~85–90 s` (`~4.0 ms/frame`). To hit hard real-time budgets on a mobile SoC (`<= 1.5 ms/frame` @ 20 Hz, zero GC pauses) and unlock `< 6 s` full-drive PC replays, the entire engine was implemented in modular **C++17** (`app/src/main/cpp/radar_perception_core/`):

| Metric | Python Reference | Shared C++17 Core | Speedup / Guarantee |
| :--- | ---: | ---: | :--- |
| **Mean Latency / Frame** | `4.00 ms` | **`0.245 ms`** (`245 µs`) | **`16.3×` faster** |
| **Per-Frame Heap `new`/`malloc`** | NumPy temp arrays | **`0` allocations** | Zero GC jitter / zero fragmentation |
| **Floating-Point Determinism** | IEEE-754 | `-O3 -fno-fast-math` | Bit-safe NaN sentinels (`std::isfinite`) |
| **500-Frame Parity (`test_native_parity`)** | Baseline | `max|dvy| = 0.00000 m/s`, `motion = 99.75%`, `zone = 99.17%`, `conf_tracks = 1081 vs 1082` | Verified every commit |

### Modular File Breakdown
- `include/rpc_types.h` + `rpc_api.h`: Flat `extern "C"` ABI (fixed caps: `RPC_MAX_POINTS=1024`, `RPC_MAX_TRACKS=128`, `RPC_GRID_CELLS=19200`, `RPC_MAX_STRUCTURES=64`).
- `src/ego/`: `doppler_ransac.cpp`, `ego_motion.cpp`
- `src/physics/`: `multipath_tagger.cpp`, `physics_preprocessor.cpp`
- `src/grid/`: `occupancy_grid.cpp` (stacked bilinear loop over SoA arrays)
- `src/scene/`: `connected_components.cpp` (flat `int32_t bfs_queue[19200]`), `structure_classifier.cpp`, `road_corridor.cpp`, `track_promoter.cpp`
- `src/tracking/`: `polar_dbscan.cpp`, `imm_ekf.cpp` (unrolled 2×2/3×3/6×6 ops), `gtrack_manager.cpp`

---

## 2. Android NDK JNI & Bug #29 Real-Time Thread Isolation

On Exynos/Snapdragon Android phones, running heavy compute on or blocking the UART reader causes 3.125 Mbps packet drops (`Bug #29`). RoadSense isolates the custom tracker cleanly:

1. **Sacred Raw Logging Rule:** `RadarSerialService` (`THREAD_PRIORITY_URGENT_AUDIO`) + `RadarSessionRecorder` write untouched raw TI packets to `radar_frames.bin` with **zero** custom-tracker coupling.
2. **Isolated Background Worker (`RadarViewModel`):** `customPerceptionWorker` runs asynchronously on its own background thread—and **auto-activates only when needed** (`Src:Custom`, `Src:Dual`, `DOGMa ON`, or `Struct ON`), staying at **0% CPU** when `Src:Onb` + `DOGMa OFF` + `Struct OFF`.
3. **Thermal Guard:** Automatically pauses live custom inference (never stopping `radar_frames.bin`) if `ThermalSeverity.CRITICAL` is reached.
4. **Zero-GC Primitive JNI Transfer (`jni_bridge.cpp` ↔ `RadarPerceptionNative.kt`):**
   - `outTracksFlat`: `TRACK_STRIDE = 18` floats (`tid, x, y, vx, vy, major, minor, oriDeg, state, isStat, confPct, numPts, exSnr, classHint, z, semanticSource, adasZone, classConfPct`)
   - `outStructsFlat`: `STRUCT_STRIDE = 10` floats
   - `outCellsFlat`: `CELL_STRIDE = 4` floats (`only packed when DOGMa ON`)
   - `outCorridorFlat`: `180` floats (`x_center[60], x_left_free[60], x_right_free[60]` truncated cleanly at `drivable_length_m`)

### Live OpenGL ES 3.0 BEV Rendering (`BevGlVertexPacker.kt`)
- **Tracks:** `D* VEH` (Cyan), `D* VRU` (Magenta), `S* PRK` (Orange), `S* HAZ` (Amber), `P*/S* POLE` (Yellow), `W*/S* BARR` (Crimson).
- **`DOGMa ON`:** Smooth purple corridor ribbon + 0.5 m occupied grid cells (`WALL` crimson, `BUILDING` violet, `FOLIAGE` green, `OVERHEAD` sky blue, `OBJECT` amber).
- **`Struct ON`:** Outlined low-opacity PCA polygons (`POLE_EXEMPT` cyan, `HARD_GUARD` orange-red, `ROAD_OBJECT` amber, `FOLIAGE_CURB` green, `WALL` crimson, `BUILDING` violet).

---

## 3. Compact Live Sidecar (`custom_perception_live.bin`) & Single-Pass MCAP Pipeline

To enable **3-way Foxglove comparison** without wasting flash I/O dumping 19,200 grid cells at 20 Hz (`~1.4 GB` per 30-min drive):
- **On Phone (`CustomPerceptionSessionRecorder.kt`):** Records `radar/custom_perception_live.bin` containing frame headers, ego state, promoted/tracked `RpcTrackOutput`s, `SceneStructure`s, and `procTimeUs` (zero raw grid bloat).
- **On PC Pull (`Plan #135` / `convert_session_to_mcap.py`):**
  - Injects `/radar/custom_tracks_live` + `/radar/custom_live_diagnostics` from the phone's exact real-time run.
  - Runs the ultra-fast PC C++17 pass (`~5 s` with direct `VCU_Vehicle_Info3` wheel speed!) to inject `/radar/custom_tracks`, `/radar/custom_occupancy_grid`, `/radar/custom_point_ownership`, `/radar/road_corridor`, and `/radar/sceneanalyzer`.
  - Auto-ingests `*_vision_tracks.json` (YOLO26) and CAN MF4 signals + `/events` bookmarks into **one unified MCAP**.

### Fast Regeneration & Web Dashboard Upgrades
- **Zero-Copy `[0:DataEnd]` Passthrough (`replay_benchmark.py`):** Appends new custom channels without re-compressing video/CAN/IMU frames, AND automatically replaces stale `/radar/custom_*`, `/radar/road_corridor`, `/radar/sceneanalyzer` channels when re-running on an existing MCAP (preventing duplicate channels).
- **Web Dashboard (`tools/web_dashboard/index.html`):** Includes **`☑️ Pull Selected`** (`--sessions <id1> <id2>`) alongside **`⚡ Pull All New`** (`--new-only`).
