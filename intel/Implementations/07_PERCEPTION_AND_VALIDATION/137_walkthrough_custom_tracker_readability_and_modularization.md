# Walkthrough — Plan #137: Custom Radar Tracker Readability & Modularization (Phase 1 & Phase 2)

## Summary

Completed both **Phase 1 (Python)** and **Phase 2 (C++17 native core)** readability and modularization refactors with **zero behavioral changes**, verified to **100% exact numerical parity (`abs_tol=1e-12`) across all 16,192 real-drive frames** of `session_20261210_150621` on both backends.

- **Phase 1 (Python):** Committed on branch `Vision` at `730e641` (`refactor(radar-tracker): modularize Python perception core and centralize tuning`).
- **Phase 2 (C++17):** Complete, built, parity-verified, and tested — **uncommitted** awaiting your review/confirmation.

---

## Phase 1 — Python Core (`tools/radar_perception_core/`) [Committed: `730e641`]

- **Parity Tool:** Created [verify_refactor_parity.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/verify_refactor_parity.py) and captured pre-refactor golden baselines in scratch (`baseline_python_session_20261210_150621.json.gz`, `baseline_native_session_20261210_150621.json.gz`).
- **Centralized Tuning:** Created [tuning.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tuning.py) with inline explanations and `[range: ...]`/`[clamp: ...]` comments on every parameter, plus `use_json_profiles: bool = True`.
- **Clean Subpackages (Option A):** Replaced 7 flat monoliths with `ego/`, `physics/`, `grid/`, `scene/`, `tracking/` subpackages mirroring C++ 1:1.
- **Documentation:** Added README-style headers to all `.py` files and created [tools/radar_perception_core/README.md](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/README.md).
- **Verified:**
  - Real-log Python parity (`16,192` frames, `40,647` tracks, `98,625` structs, `1,620` grids): **100% EXACT MATCH (`abs_tol=1e-12`, `103.87s`)**.
  - Unit tests: `Ran 36 tests — OK (skipped=1)`.
  - JVM tests (`./gradlew testDebugUnitTest`): `BUILD SUCCESSFUL in 20s`.

---

## Phase 2 — C++17 Native Core (`app/src/main/cpp/radar_perception_core/`) [Uncommitted]

### 1. Single-Source Compile-Time Tuning
- **Created** [tuning_params.hpp](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/cpp/radar_perception_core/include/tuning_params.hpp) (`592` lines)
  - Mirrors `tuning.py` via `inline constexpr TrackerTuning kTuning{};` (zero runtime overhead):
    - `EgoMotionTuning`, `PhysicsTuning`, `OccupancyGridTuning`, `SceneAnalyzerTuning`, `PolarDbscanTuning`, `ImmEkfTuning`, `GtrackTuning`, `TrackPromoterTuning`, `EngineArbitrationTuning`.
  - Every parameter line carries an inline explanation and `[range: ...]`/`[clamp: ...]`, with exact `float`/`double` types matching original C++ literals.

### 2. Modular Extractions (1:1 Python ↔ C++ Parity)
- **Created** [static_tracker.hpp](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/cpp/radar_perception_core/src/grid/static_tracker.hpp) / [static_tracker.cpp](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/cpp/radar_perception_core/src/grid/static_tracker.cpp)
  - Extracted static obstacle CCL, residual guardrails, two-tier safety gate, persistent `S10001+` tracking, and perpendicular zero-Doppler VRU cross-cell promotion out of `occupancy_grid.cpp` (`-412` net lines trimmed in `occupancy_grid.cpp`).
- **Created** [static_arbitration.hpp](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/cpp/radar_perception_core/src/tracking/static_arbitration.hpp) / [static_arbitration.cpp](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/cpp/radar_perception_core/src/tracking/static_arbitration.cpp)
  - Extracted DOGMa static-vs-dynamic overlap classification, birth gating, and Stage 6B dominance pruning out of `gtrack_manager.cpp`.
- **Updated** [CMakeLists.txt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/cpp/radar_perception_core/CMakeLists.txt) to compile the two new `.cpp` units.

### 3. Tuning Wiring, Comments & Centralized README
- Wired every stage to `kTuning.*` (`doppler_ransac`, `ego_motion`, `multipath_tagger`, `physics_preprocessor`, `occupancy_grid`, `static_tracker`, `structure_classifier`, `road_corridor`, `track_promoter`, `polar_dbscan`, `imm_ekf`, `static_arbitration`, `gtrack_manager`, `engine`).
- Added standardized README-style top headers (**WHAT**, **HOW**, **VS. OLD ONBOARD TI TLV3 TRACKER**, **PYTHON MIRROR**, **TUNING**) across all C++ headers, sources, and utilities (`include/rpc_types.h`, `include/rpc_api.h`, `src/rpc_api.cpp`, `src/profile/sensor_profile.*`, `src/math/matrix_ops.hpp`, `src/math/scalar_utils.hpp`, `src/grid/grid_constants.hpp`, `jni/jni_bridge.cpp`).
- Fixed minor comment references (`native_bridge.py` → `native_engine.py`, `types.py` → `data_models.py`) and replaced `D*/S*` inside the `/** ... */` block comment in [track_promoter.hpp](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/cpp/radar_perception_core/src/scene/track_promoter.hpp#L10) to eliminate the premature `*/` comment close.
- **Created** [app/src/main/cpp/radar_perception_core/README.md](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/cpp/radar_perception_core/README.md) documenting the zero-GC ~1.35 MB fixed workspace, pipeline flow, 1:1 C++ ↔ Python map, comparison vs. legacy TI TLV3, `tuning_params.hpp` guide, and build/parity commands.

*Diff summary:* 35 tracked files modified (`+1136 / -983`) + 6 new C++ files/README (`tuning_params.hpp`, `static_tracker.hpp/.cpp`, `static_arbitration.hpp/.cpp`, `README.md`). Unrelated untracked `intel/Custom_tracker_Overview.svg` was left untouched.

---

## Phase 2 Validation Results

### 1. Native C++17 Shared Library Build
```text
[ 22%] Linking CXX shared library radar_perception.dll
[100%] Built target radar_perception
[build_native] SUCCESS -> C:\Users\rakadu1.AHEAD\AndroidStudioProjects\RoadSense\tools\radar_perception_core\bin\radar_perception.dll (457,111 bytes)
```
Zero compile errors, zero warnings.

### 2. Real-Log 100% Native Parity Check (`session_20261210_150621`)
```text
[Parity] Running backend=native on D:\Work\Android_logs\DECEMBER\session_20261210_150621 (max_frames=0, grid_stride=10)...
[+] Direct VCU CAN wheel speed aligned: VCU_Info3=16,192/16,192, VCU_Info1 fallback=0/16,192
[Parity] Done in 11.54s | frames=16,192 | tracks=39,993 | structs=97,886 | grids=1,620 | wheel_speeds=True
[PASS] 100% EXACT MATCH across all 16,192 frames (tracks=39,993, structs=97,886, grids=1,620, abs_tol=1e-12).
```
*(Slightly faster than the pre-refactor `11.73s` baseline.)*

### 3. Full Unit & Native C++ Parity Suite
```text
Ran 36 tests in 1.911s
OK (skipped=1)
```
*(The 1 skipped test is the optional `logs/session_20261209_172815` check.)*

---

## Next Steps
- Review the uncommitted Phase 2 C++ diff and let me know when you'd like to commit it (e.g., via `/auto-commit`).
- Optional follow-up: split `tools/radar_perception_core/replay_benchmark.py` (`1,193` lines) or trim `gtrack_manager.py`/`.cpp` further if desired.
