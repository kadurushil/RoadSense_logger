# Plan #135: End-to-End Live Sidecar Recording, Single-Pass MCAP Injection & Web Dashboard Integration

> **Plan ID:** `135` (Phase 3B — End-to-End Live + Offline Pipeline Integration)  
> **Folder:** `intel/Implementations/07_PERCEPTION_AND_VALIDATION/`  
> **Status:** Draft — Awaiting User Review & Approval  
> **Depends On:** Plan `#134` (Shared C++17 Core — `radar_perception.dll` & Android NDK `libradar_perception.so`)  

---

## 1. Goal Description & Direct Architectural Answers

Now that the **same modular C++17 perception core** runs both on Android (`< 1.5 ms/frame` @ 20 Hz) and on PC (`0.29 ms/frame`, `~2,500 fr/s`), we need to close the loop from **Live Recording on the Phone → Automated ADB Pull → Foxglove MCAP → Web Dashboard**:

### Question A: What happens during live Android recording, and how do we store live custom tracker data?
1. **Current State (Post-Plan #134):** If the user has `Src:Cust`, `Src:Dual`, or `DOGMa ON` active while recording, `RadarPerceptionWorker` continues running on its isolated `RoadSense-PerceptionThread` (`THREAD_PRIORITY_DEFAULT`, `< 1.5 ms/frame`, zero impact on USB `URGENT_AUDIO` or `radar_frames.bin`), **but does not yet persist its outputs to disk**. If `Src:Onb` and `DOGMa OFF`, the custom engine sleeps at `0% CPU`.
2. **Proposed Live Sidecar (`radar/custom_perception_live.bin`):**
   - **Sacred Logging Guarantee:** `radar/radar_raw_stream.bin` and `radar/radar_frames.bin` remain **100% raw untouched TI packets**.
   - Whenever recording is active and the custom engine is running, a lightweight background `CustomPerceptionSessionRecorder` (`THREAD_PRIORITY_BACKGROUND`, 32 KB buffered stream — identical pattern to `RadarSessionRecorder`) writes an immutable binary sidecar **`session_YYYYMMDD_HHMMSS/radar/custom_perception_live.bin`** (`RCPC` v1 format).
   - **What it stores (`~500 B/frame`, `~15–20 MB` per 30-min drive, zero GC):** per-frame `host_mono_ns`, `radar_frame_seq`, on-device `proc_time_us`, `EgoState`, road-corridor average offsets, confirmed/tentative tracks (`D*` & `S*`), and `SceneStructure` detections.
   - **Why we do NOT dump 19,200 occupancy grid cells per frame on the phone:** Storing raw 19,200-cell grids at 20 Hz would add ~1.4 GB per 30-min drive and risk flash I/O contention. Instead, the compact sidecar preserves **100% of what the phone computed in real time** (including live phone-IMU behavior and real-time `proc_time_us` jitter), while the PC C++17 engine can reconstruct the exact DOGMa occupancy grid in **~10 seconds** during post-processing!

### Question B: Why integrate C++17 inline inside `convert_session_to_mcap.py` instead of 2-pass MCAP copying?
Today, `replay_benchmark.py` runs as a **second pass** that has to re-read an entire `.mcap` file (~20s prescan) and copy 1 GB+ of H.264 video into a duplicate `*_dual_tracker.mcap`.

By integrating the shared C++17 engine **directly inside `convert_session_to_mcap.py`**:
- `convert_session_to_mcap.py` **already has** every decoded radar frame, 200 Hz IMU yaw rate, GNSS speed, AND the already-loaded `can_bundle` (zero-lag CANedge2 `VCU_Vehicle_Info3.ETS_VCU_trueWheel_Speed_kph`, which the phone does not have live!).
- Running `NativeRadarPerceptionEngine` inline adds only **~8–12 seconds** to a 28,176-frame conversion — producing ONE unified `session_YYYYMMDD_HHMMSS.mcap` containing Onboard TLV3, PC C++17 Dual-Path (+ DOGMa + Road Corridor + SceneAnalyzer), AND (when recorded on phone) Phone Live C++17 tracks + latency telemetry!

```mermaid
flowchart TD
    subgraph Phone["Android App (Live Drive)"]
        UART["3.125 Mbps UART (URGENT_AUDIO)"] --> RawRec["RadarSessionRecorder\nradar_frames.bin (UNTOUCHED)"]
        UART --> Dec["RadarTlvDecoder"]
        Dec --> Worker["RadarPerceptionWorker\n(C++17 .so · <1.5 ms)"]
        Worker -->|"When REC + Active"| SidecarRec["CustomPerceptionSessionRecorder\nradar/custom_perception_live.bin (~500 B/fr)"]
        Worker --> LiveGL["OpenGL ES 3.0 BEV\n(Src:Onb / Cust / Dual + DOGMa)"]
    end

    subgraph PC["PC Pipeline (Web Dashboard / ADB Auto-Pull)"]
        ADB["sync_and_process_sessions.py\nPulls session_* recursively"] --> Check{"custom_perception_live.bin\npresent?"}
        Check -->|"YES (Live Recorded)"| LiveInj["Inject /radar/custom_tracks_live\n& /radar/custom_live_diagnostics"]
        Check -->|"NO (Not Recorded)"| Recomp["Run C++17 radar_perception.dll inline\n(~2,500 fr/s · uses CANedge2 wheel speed)"]
        LiveInj -->|"Auto Mode (also enrich DOGMa + CAN wheel)"| Recomp
        Recomp --> MCAP["Single-Pass session_YYYYMMDD_HHMMSS.mcap\n(/radar/tracks + /radar/custom_* + /radar/road_corridor\n+ /radar/sceneanalyzer + /radar/custom_tracks_live)"]
    end

    RawRec --> ADB
    SidecarRec --> ADB
    MCAP --> Foxglove["Foxglove Studio\n3-Way Live vs. PC vs. Onboard Comparison"]
```

---

## 2. User Review Required & Open Questions

> [!IMPORTANT]
> **Thermal & Bug #29 Safety During Live Android Recording:**
> `CustomPerceptionSessionRecorder` runs on a separate `THREAD_PRIORITY_BACKGROUND` executor (never touching `RadarSerialService` or `RadarSessionRecorder`). If `ThermalMonitor` reports `ThermalSeverity.CRITICAL` during a hot summer drive, live custom tracking can automatically pause (while `radar_frames.bin` keeps recording untouched, so PC post-processing seamlessly fills in the custom tracks later!).

Please confirm your preferences on these **4 design choices**:

1. **Android Live Recording Policy:** When the user hits **REC** on the phone, when should `radar/custom_perception_live.bin` be recorded?
   - **(A — Recommended):** Record the live sidecar automatically **whenever `Src:Cust`, `Src:Dual`, or `DOGMa ON` is active** (if the user left `Src:Onb` + `DOGMa OFF`, custom tracker stays at 0% CPU and PC auto-generates everything on ADB pull).
   - **(B):** Always run & record the live sidecar on every REC session (using ~2% CPU) unless `ThermalSeverity.CRITICAL` triggers auto-pause.
2. **PC `Auto` Mode Behavior When Live Sidecar Exists:** When `sync_and_process_sessions.py` pulls a session that **already has** `radar/custom_perception_live.bin`, should `--custom-tracker auto`:
   - **(A — Recommended):** Inject **BOTH** `/radar/custom_tracks_live` + `/radar/custom_live_diagnostics` (exact phone real-time run) **AND** run the fast ~10s PC C++17 pass (with CANedge2 direct wheel speed + full DOGMa grid + point ownership) into `/radar/custom_tracks` + `/radar/custom_occupancy_grid`? *(Gives 3-way Onboard vs. Phone-Live vs. PC-CAN-Wheel comparison + full DOGMa grid in one MCAP!)*
   - **(B):** Skip PC recompute when the live sidecar exists and inject ONLY `/radar/custom_tracks_live` (zero DOGMa grid in MCAP unless user clicks "Recompute").
3. **Web Dashboard Default for `--mcap` Syncs:** Should **Custom Tracker (`--custom-tracker auto`)** be **enabled by default** in Web Dashboard `Sync & Process` and `MCAP Export` so every newly pulled drive automatically includes Custom Tracks, DOGMa Grid, Road Corridor & SceneAnalyzer in Foxglove? *(Recommended: Yes — adds only ~8–12s per 20-min drive with C++17 DLL.)*
4. **Foxglove Embedded Layout Update:** Should we update the embedded `RoadSense_Cockpit_Layout.json` so `/radar/custom_tracks`, `/radar/custom_occupancy_grid`, `/radar/road_corridor`, `/radar/sceneanalyzer`, and `/radar/custom_tracks_live` are pre-registered in the 3D scene panel out of the box? *(Recommended: Yes.)*

---

## 3. Compact Sidecar Binary Schema (`radar/custom_perception_live.bin`)

Designed for zero-GC writing on Android (`DataOutputStream` big-endian, matching `radar_frames.bin`'s `ROAD` header convention) and O(1) `struct.unpack` reading in Python:

```text
File Header (16 bytes, Big-Endian):
  [00..03] char[4]  magic           = "RCPC" (0x52, 0x43, 0x50, 0x43)
  [04..05] uint16   format_version  = 1
  [06..07] uint16   abi_version     = 13400
  [08..11] float32  z_sign          = -1.0f (or +1.0f from bundled profile)
  [12..15] uint32   reserved_flags  = 0

Per-Frame Record (variable length, ~400–800 bytes typical):
  [00..03] char[4]  frame_magic     = "FRAM"
  [04..11] uint64   host_mono_ns    (exact match with radar_frames.bin ROAD header!)
  [12..15] uint32   radar_frame_seq (TI frameNumber for 1:1 timestamp join)
  [16..19] float32  proc_time_us    (measured native C++17 execution time on device)
  [20..55] EgoState (9 x float32/int32 = 36 bytes):
           vx, vy, yaw_rate, is_standstill, source_tier, dx, dy, dyaw, inlier_ratio
  [56..63] CorridorSummary (2 x float32 = 8 bytes):
           left_wall_mean_off_m, right_wall_mean_off_m
  [64..65] uint16   num_tracks
  [66..67] uint16   num_structures
  [tracks] num_tracks x 48 bytes (12 x float32/int32):
           tid, x, y, vx, vy, major, minor, orientation_deg, state, is_stationary, confidence_pct, class_hint
  [structs] num_structures x 40 bytes (10 x float32/int32):
           label, sid_num, cx_m, cy_m, l_maj_m, l_min_m, angle_rad, area_m2, eig_ratio, min_d_center_m
```

- **Timestamp Alignment:** Every `FRAM` record carries the exact `host_mono_ns` and `radar_frame_seq` from the originating `RadarFrame`, so `convert_session_to_mcap.py` aligns live custom tracks to the exact UTC nanosecond clock of `/radar/points` and `/radar/tracks` with **0.0 ms drift**.

---

## 4. Proposed Changes

### Milestone 35A — Android Live Sidecar Recorder (`app/`)

- **`[NEW]` `app/src/main/java/com/bajajauto/roadsense/recording/CustomPerceptionSessionRecorder.kt`**:
  - Single-thread `THREAD_PRIORITY_BACKGROUND` buffered writer (`32 KB` `BufferedOutputStream` + `DataOutputStream`) matching `RadarSessionRecorder` lifecycle (`startRecording(session)`, `recordSnapshot(snap)`, `stopRecording(): Long`).
  - Writes `session_YYYYMMDD_HHMMSS/radar/custom_perception_live.bin` (`RCPC` v1 format) and updates `session_metadata.json` (`activeStreams` + `customTrackerFrames` count).
  - Never blocks `RadarPerceptionWorker` (bounded non-blocking queue; drops sidecar log frame if disk stalls rather than stalling live perception).
- **`[MODIFY]` `app/src/main/java/com/bajajauto/roadsense/perception/CustomPerceptionSnapshot.kt` & `RadarPerceptionNative.kt` & `jni_bridge.cpp`**:
  - Extend `CustomPerceptionSnapshot` with lightweight `structuresFlat` (`numStructures * 10` floats, max 64 structures) and `inlierRatio` / `deltaX/Y/Yaw` so the sidecar captures complete live scene structures alongside tracks.
- **`[MODIFY]` `app/src/main/java/com/bajajauto/roadsense/ui/RadarViewModel.kt`**:
  - Hook `customPerceptionSessionRecorder.startRecording(session)` / `stopRecording()` into the existing recording lifecycle alongside `imuSessionRecorder` and `gnssSessionRecorder`.
  - Forward `CustomPerceptionSnapshot` from `customPerceptionWorker` to `customPerceptionSessionRecorder` when recording is active.
  - Add thermal guard: if `thermalSeverity == ThermalSeverity.CRITICAL`, pause live custom worker automatically and log a single `AppLogger.w` banner.
- **`[NEW]` `app/src/test/java/com/bajajauto/roadsense/recording/CustomPerceptionSidecarFormatTest.kt`**:
  - JVM unit test verifying `RCPC` v1 binary header + multi-frame serialization & byte-exact round-trip parsing.

---

### Milestone 35B — Shared Custom MCAP Writers & Single-Pass `convert_session_to_mcap.py` (`tools/`)

- **`[NEW]` `tools/radar_perception_core/sidecar_reader.py`**:
  - Fast Python reader for `radar/custom_perception_live.bin` (`RCPC` v1) returning frame-indexed `LiveCustomFrame` records keyed by `radar_frame_seq` / `host_mono_ns` (gracefully handles truncated EOF if phone battery died mid-drive!).
- **`[NEW]` `tools/radar_perception_core/mcap_writers.py`**:
  - Extracts and centralizes all custom Foxglove Protobuf builders from `replay_benchmark.py` so both `convert_session_to_mcap.py` and `replay_benchmark.py` share one single source of truth:
    - `/radar/custom_tracks` (`foxglove.SceneUpdate`, cyan `D*` + amber `S*`)
    - `/radar/custom_tracks_live` (`foxglove.SceneUpdate`, emerald/magenta outline for phone-live vs. PC comparison)
    - `/radar/custom_live_diagnostics` (`roadsense.CustomTrackerDiag` JSON/Protobuf schema: `proc_time_us`, `ego_vy_mps`, `source_tier`, `num_tracks`, `is_standstill`)
    - `/radar/custom_point_ownership` (`foxglove.PointCloud`)
    - `/radar/custom_occupancy_grid` (`foxglove.Grid`)
    - `/radar/road_corridor` (`foxglove.SceneUpdate`, smooth average-width ribbon)
    - `/radar/sceneanalyzer` (`foxglove.SceneUpdate`, disjoint `BUILDING`/`WALL`/`POLE_EXEMPT` with persistent `B*`/`W*` IDs)
- **`[MODIFY]` `tools/convert_session_to_mcap.py`**:
  - Add parameters & CLI flags:
    - `--custom-tracker {auto,recompute,live-only,off}` (default `auto`)
    - `--custom-backend {auto,native,python}` (default `auto` — uses `radar_perception.dll` when present, falls back to Python cleanly)
    - `--custom-grid-stride N` (default `2` = 10 Hz DOGMa grid; `0` = tracks only)
  - Pull direct VCU wheel speed (`VCU_Vehicle_Info3.ETS_VCU_trueWheel_Speed_kph` / `VCU_Vehicle_Info1`) **directly from the already-loaded `can_bundle`** in memory (zero extra MCAP prescan!).
  - Emit `[PROGRESS]` SSE events (`"Running C++17 Custom Radar Tracker..."`) so the Web Dashboard progress bar updates smoothly in real time.
  - Update embedded `RoadSense_Cockpit_Layout.json` (if present) with topic entries for the custom channels.
- **`[MODIFY]` `tools/radar_perception_core/replay_benchmark.py`**:
  - Delegate MCAP writer helpers to `mcap_writers.py` to eliminate code duplication.

---

### Milestone 35C — Automated Sync Pipeline & Web Dashboard Backend (`tools/`)

- **`[MODIFY]` `tools/sync_and_process_sessions.py`**:
  - Note: ADB recursive `find` ALREADY pulls `radar/custom_perception_live.bin` automatically when present on the phone!
  - Add CLI flags `--custom-tracker {auto,recompute,live-only,off}` (default `auto`), `--custom-backend {auto,native,python}`, and `--custom-grid-stride N` (default `2`), forwarding them directly to `convert_session_to_mcap(...)`.
  - Log a clear 1-line summary per session: e.g., `[+] Custom Tracker: LIVE sidecar detected (14,210 frames) + fast PC C++17 DOGMa enrichment` OR `[+] Custom Tracker: No live sidecar -> auto-running C++17 native core (~2,500 fr/s)`.
- **`[MODIFY]` `tools/roadsense_web_server.py`**:
  - Add `get_custom_tracker_status()` returned inside `/api/status`:
    - Checks `tools/radar_perception_core/bin/radar_perception.dll` existence + loads `rpc_api_version()` (`13400`), reporting `native_ready`, `abi_version`, and `fallback_mode`.
  - Enrich `/api/sessions` metadata (or add `session_badges` map) so the Web Dashboard can show whether each local session has `has_live_custom_bin`, `has_mcap`, and `has_vision_json`.
  - Allow `/api/run` to invoke `tools/radar_perception_core/build_native.py` (for 1-click DLL rebuild from the browser) and `tools/radar_perception_core/replay_benchmark.py` (for fast standalone benchmark / overlay MCAP).

---

### Milestone 35D — Web Dashboard UI (`tools/web_dashboard/index.html`)

- **Top Status Bar:** Add a compact **`C++17 Core: Ready (v13400)`** / **`C++17 Core: Build Needed`** status pill alongside `ADB`, `GPU`, and `Vision` (clicking it triggers 1-click `build_native.py` rebuild with live SSE logs!).
- **Tab 1 (`Sync & Process`) & Tab 2 (`MCAP Export`):**
  - Add **Custom Radar Tracker** selector right under MCAP options:
    - `Auto (Live Sidecar + Fast C++17 DOGMa)` *(default)*
    - `PC C++17 Recompute Only (Ignore Live Sidecar)`
    - `Live Sidecar Only (No PC Recompute)`
    - `Off (Onboard TLV3 Only)`
  - Add **DOGMa Grid Stride** selector (`10 Hz / Stride 2 (Default)`, `20 Hz / Stride 1`, `5 Hz / Stride 4`, `Tracks Only / Stride 0`).
- **Tab 2 (`MCAP Export`) — Quick Re-Process / Benchmark Card:**
  - Show a live indicator badge next to the selected session (`📱 Live Custom Log Found` vs. `💻 PC C++17 Post-Process Ready`).
  - Add a **1-Click "Benchmark Onboard vs. Custom (Scorecard)"** button running `replay_benchmark.py --backend native` on any selected session and streaming the head-to-head table live into the console pane!

---

## 5. Verification Plan

### Automated Verification
1. **Android JVM Tests (`./gradlew testDebugUnitTest --no-daemon`):**
   - `CustomPerceptionSidecarFormatTest` writes a synthetic 20-frame `RCPC` v1 binary file and verifies exact byte layout, header magic, track/structure fields, and zero-exception close.
2. **Cross-Language Sidecar Parity Test (Kotlin → Python):**
   - Python unit test `test_sidecar_and_mcap_integration.py` verifies `sidecar_reader.py` parses `RCPC` v1 files (including truncated-EOF crash resilience) and injects `/radar/custom_tracks_live` + `/radar/custom_live_diagnostics` cleanly.
3. **Single-Pass `convert_session_to_mcap.py` Integration Test:**
   - Run `convert_session_to_mcap.py` on a real session (`logs/session_20261209_172815`) with `--custom-tracker auto` (no live sidecar → triggers inline C++17 native core) and verify:
     - Completes in single pass (~20–30s total including video + CAN + C++17 custom tracker!).
     - Generated `.mcap` contains all expected channels (`/radar/points`, `/radar/tracks`, `/radar/custom_tracks`, `/radar/custom_point_ownership`, `/radar/custom_occupancy_grid`, `/radar/road_corridor`, `/radar/sceneanalyzer`) with valid summary index and 0 schema errors.
4. **Web Dashboard Smoke Test:**
   - Run `python tools/roadsense_web_server.py --test-init` and verify `/api/status` reports `custom_tracker.native_ready == true` and `abi_version == 13400`.

### Manual Verification (User)
1. Open Web Dashboard (`http://localhost:8088`), confirm `C++17 Core: Ready (v13400)` pill is green, pull a new drive with `⚡ Pull All New`, and open the resulting `.mcap` directly in Foxglove Studio.
2. Record a short 2-minute drive with `Src:Dual` active on the phone, pull via Web Dashboard, and verify BOTH `/radar/custom_tracks_live` (phone real-time) and `/radar/custom_tracks` (PC + CANedge2 wheel speed) align cleanly in Foxglove alongside `/radar/tracks` (Onboard TLV3).
