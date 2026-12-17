# Walkthrough #135: End-to-End Live Sidecar Recording, Single-Pass MCAP Injection & Web Dashboard Integration

> **Plan Implemented:** [135_plan_web_dashboard_and_live_custom_tracker_mcap_pipeline.md](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/135_plan_web_dashboard_and_live_custom_tracker_mcap_pipeline.md)  
> **Prior Commits (Plan #134):** `132d146` (`CLASS_TRACK_v0.1` C++17 Core), `229da8b` (Android NDK/JNI & 3D BEV), `ea0eaaa` (Python `ctypes`, parity tests & docs)  
> **Status:** Complete & Verified  

---

## 1. Android Live Sidecar Recording & Thermal Guard (Milestone 35A)

- **[CustomPerceptionSessionRecorder.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/recording/CustomPerceptionSessionRecorder.kt):**
  - Dedicated `THREAD_PRIORITY_BACKGROUND` 32 KB buffered writer emitting `session_YYYYMMDD_HHMMSS/radar/custom_perception_live.bin` (`RCPC` v1 big-endian binary format, `~500 B/frame`).
  - Lazy file creation: if a drive is recorded with `Src:Onb` + `DOGMa OFF`, zero bytes are written and no empty sidecar file is created.
  - **Sacred Logging Guarantee:** `radar_raw_stream.bin` and `radar_frames.bin` remain 100% raw untouched TI packets.
- **[jni_bridge.cpp](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/cpp/radar_perception_core/jni/jni_bridge.cpp), [CustomPerceptionSnapshot.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/perception/CustomPerceptionSnapshot.kt), [RadarPerceptionNative.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/perception/RadarPerceptionNative.kt):**
  - Extended JNI output with `SceneStructure` boxes (`max 64 × 10 floats`), ego frame-to-frame deltas (`deltaX/Y/Yaw`), `ransacInlierRatio`, and per-track `classHint`.
- **[RadarViewModel.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/RadarViewModel.kt):**
  - Hooks `customPerceptionSessionRecorder` into session start/stop/release alongside IMU & GNSS recorders.
  - Auto-pauses live custom tracker execution if `ThermalSeverity.CRITICAL` is reached (while `radar_frames.bin` keeps recording untouched for PC post-processing).

---

## 2. Shared MCAP Writers & Single-Pass `convert_session_to_mcap.py` (Milestone 35B)

- **[sidecar_reader.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/sidecar_reader.py):**
  - Fast `struct.unpack` reader for `RCPC` v1 `radar/custom_perception_live.bin`, resilient to truncated EOF if power is lost mid-drive.
- **[mcap_writers.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/mcap_writers.py):**
  - `extract_wheel_speeds_from_can_bundle(...)`: aligns zero-lag direct VCU CAN wheel speed (`VCU_Vehicle_Info3.ETS_VCU_trueWheel_Speed_kph` / `VCU_Vehicle_Info1.ETS_VCU_VehSpeed_Act_kmph`) directly from the in-memory `CanSessionBundle` (eliminating the 20s MCAP prescan!).
  - `inject_custom_perception_into_mcap(...)`: single-pass injector supporting `auto`, `recompute`, `live-only`, and `off`:
    - When `radar/custom_perception_live.bin` exists (`auto` / `live-only`): writes `/radar/custom_tracks_live` (mint/emerald Foxglove style) + `/radar/custom_live_diagnostics` (JSON `proc_time_us`, `source_tier`, `ego_vy_mps`).
    - In `auto` / `recompute`: runs shared C++17 `radar_perception.dll` inline (`~2,500 fr/s`) and writes `/radar/custom_tracks`, `/radar/custom_point_ownership`, `/radar/custom_occupancy_grid` (strided), `/radar/road_corridor`, and `/radar/sceneanalyzer`.
- **[convert_session_to_mcap.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/convert_session_to_mcap.py) & [RoadSense_Cockpit_Layout.json](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/foxglove_layouts/RoadSense_Cockpit_Layout.json):**
  - Added `--custom-tracker {auto,recompute,live-only,off}` (default `auto`), `--custom-backend {auto,native,python}`, and `--custom-grid-stride N` (default `2` = 10 Hz).
  - Pre-registered custom tracker, DOGMa, road corridor, sceneanalyzer, and live-sidecar topics inside `RoadSense_Cockpit_Layout.json`.

---

## 3. Sync Pipeline & Web Dashboard Integration (Milestones 35C & 35D)

- **[sync_and_process_sessions.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/sync_and_process_sessions.py):**
  - Automatically pulls `radar/custom_perception_live.bin` alongside all other session files and forwards `--custom-tracker`, `--custom-backend`, and `--custom-grid-stride` straight into `convert_session_to_mcap(...)`.
- **[roadsense_web_server.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/roadsense_web_server.py) & [index.html](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/web_dashboard/index.html):**
  - **Header Status Pill (`C++17 Core: Ready (v13400)`):** Live DLL/ABI probe via `/api/status` with 1-click rebuild (`build_native.py`).
  - **Sync & Process + MCAP Export Controls:** Added **Custom Radar Tracker** mode dropdown (`Auto` default) and **DOGMa Grid Stride** dropdown (`10 Hz / Stride 2` default).
  - **Session Sidecar Badge & 1-Click Benchmark:** Shows `📱 Live Custom Sidecar Found` vs. `💻 PC C++17 Auto-Recompute Ready` on selected sessions and adds **`⚡ Benchmark Onboard vs Custom`** directly in the MCAP Export tab.

---

## 4. Verification Summary

| Verification Gate | Result |
|---|---|
| **Android NDK Native Build** (`arm64-v8a` + `armeabi-v7a`) | **PASSED** (0 errors, 0 warnings) |
| **Android JVM Unit Tests** (`./gradlew testDebugUnitTest --no-daemon`) | **BUILD SUCCESSFUL (40s)** — includes `CustomPerceptionSidecarFormatTest` |
| **Python Unit, Parity & Sidecar Tests** (`tools/radar_perception_core/tests`) | **`30/30 OK` (3.89s)** — includes `RCPC` v1 round-trip, truncated-EOF resilience, `CanSessionBundle` wheel speed & web server status probe |
| **Single-Pass MCAP Integration** (`convert_session_to_mcap.py` on `session_20261207_143652`) | **PASSED (0.50s)** — wrote `44/44` `/radar/custom_tracks`, `/radar/custom_point_ownership`, `/radar/road_corridor`, `/radar/sceneanalyzer` + `22` strided `/radar/custom_occupancy_grid` messages |
| **Web Dashboard Smoke Test** (`roadsense_web_server.py --test-init`) | **PASSED** (`http://127.0.0.1:8088` initialized cleanly) |
