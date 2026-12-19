# RoadSense: Future Enhancements & Pending Tasks Backlog

> **Purpose:** Centralized roadmap and feature backlog for pending architectural upgrades, hardware integrations, and user experience enhancements across RoadSense.  
> **Document Location:** `Future_stuff.md`  
> **Maintainers:** RoadSense Engineering & Autonomous AI Coding Agents  

---

## 1. Camera Subsystem Upgrades

### 1.1 Start Camera Preview Closed by Default (Lag Elimination) [COMPLETED]
* **Status:** Implemented. Camera preview starts closed/muted by default on every app launch. Viewfinder is activated on-demand via the "Enable Viewfinder" button or eye icon toggle. In-memory state is preserved across tab navigation during an active session and resets to off upon app restart.
* **Feature Requirement:**
  * The camera preview should start **closed/paused by default** when opening the Camera tab.
  * Provide an explicit **"Enable Preview"** / **"Preview Muted"** toggle button.
  * During active session recording, recording can continue in the background with the preview surface detached/muted to save thermal budget and prevent any UI lag.

### 1.2 Interactive Tap-to-Focus with Metering Regions & AE Lock [COMPLETED]
* **Status:** Implemented. Viewfinder touch gestures capture normalized coordinates, map to sensor active array with orientation compensation, trigger single-shot AF sweep & AE precapture, and lock both focus distance (`CONTROL_AF_MODE_AUTO` + `IDLE`) and auto-exposure (`CONTROL_AE_LOCK = true`). Visual feedback includes an interactive target reticle (`AF/AE LOCK`) and a one-tap `[Reset Lock]` button.

### 1.3 Optical Hyperfocal / Infinity Focus Mode [COMPLETED]
* **Status:** Implemented. Setting `CaptureRequest.CONTROL_AF_MODE = CONTROL_AF_MODE_OFF` with `CaptureRequest.LENS_FOCUS_DISTANCE = 0.0f` (diopters) physically clamps the lens motor to optical infinity (>= 3m), preventing windshield dust, glare, and wiper blades from stealing focus. Seamlessly integrated with session recording.

### 1.4 Autonomous Dual-Zone Luminance Analysis (Dynamic Sky-Bloom Elimination)
* **Problem:** In forward-facing automotive cameras, the upper 30–40% of the frame captures bright ambient sky, direct sunlight, and cloud glare. Default matrix/evaluative 3A metering averages over the entire scene, causing the camera's ISP to aggressively lower exposure. As a result, the bottom 60–70% of the frame (road asphalt, oncoming vehicles, shadows, license plates, and lane markers) becomes severely underexposed and plunged into dark shadows.
* **Algorithmic Architecture (Approach 3: Real-Time Dual-Zone Photometric Contrast):**
  1. **Dual-Zone Luminance Partitioning:**
     - The scene is partitioned along real-world orientation into two photometric zones:
       - **Zone 1 (Sky / Upper 35%):** $\mathcal{Z}_{\text{sky}} = \{ (x, y) \mid y \in [0.0, 0.35], x \in [0.1, 0.9] \}$
       - **Zone 2 (Road / Lower 65%):** $\mathcal{Z}_{\text{road}} = \{ (x, y) \mid y \in [0.35, 1.0], x \in [0.1, 0.9] \}$
  2. **Photometric Contrast Ratio Evaluation:**
     - A lightweight background analyzer samples frame luminance at 5–10 Hz (e.g. from downsampled Y-luminance buffers or Camera2 metadata):
       $$R_{\text{contrast}} = \frac{\bar{L}_{\text{sky}}}{\bar{L}_{\text{road}}}$$
     - **Condition A (Sky Bloom / Harsh Daytime):** $R_{\text{contrast}} \ge 2.0$  
       $\rightarrow$ Sky is blowing out the scene. Restrict `CaptureRequest.CONTROL_AE_REGIONS` strictly to $\mathcal{Z}_{\text{road}}$ and apply adaptive EV boost ($+0.5$ to $+1.0$ EV) to maintain road visibility.
     - **Condition B (Balanced / Overcast):** $1.0 \le R_{\text{contrast}} < 2.0$  
       $\rightarrow$ Soft cloud cover or uniform light. Meter with center-weighted road focus with neutral EV bias ($0.0$ EV).
     - **Condition C (Night / Tunnel / Inverted):** $R_{\text{contrast}} < 1.0$  
       $\rightarrow$ Headlights on dark road or entering a tunnel. Automatically relax back to full-frame matrix metering to prevent over-amplifying noise on the dark road.
  3. **Hysteresis & Temporal Smoothing:**
     - Filter $R_{\text{contrast}}$ with an Exponential Moving Average (EMA, $\alpha = 0.2$) across consecutive frames to prevent rapid exposure oscillation under overhead power lines, traffic lights, or road bridges.
  4. **Driver Controls & Telemetry:**
     - **Mode Deck:** `AUTO ROAD AE` (Smart Dual-Zone, Default) vs `FULL MATRIX` (Legacy standard metering).
     - **Status Badge:** Live viewfinder pill displaying `ROAD AE` when sky rejection is active.
     - **Tap Lock Precedence:** Any explicit tap-to-focus lock immediately overrides the autonomous metering zone until `[Reset Lock]` is pressed.

---

## 2. CANedge2 Hardware & Ingestion Architecture

### 2.1 Unified CANedge File Explorer with OneDrive-Style Status Column
* **Problem:** Currently, having three separate modal dialogs for "ON DEVICE", "SYNCED", and "SESSION" fragments the user's mental model and forces them to jump between multiple popups to determine file status. Moreover, as the logger accumulates dozens of power-cycle folders over time, querying everything causes MCU connection latency and risks bloating Android storage.
* **Feature Requirement:**
  * **Unified Single-Window Explorer:** Replace the three separate dialogs with a single, unified file explorer dialog modeled after Windows File Explorer / OneDrive.
  * **Interactive Explorer Mockup:**
    ```text
    ┌─────────────────────────────────────────────────────────────────────────────┐
    │ 📁 CANedge File Explorer                                       [Sync] [✕]   │
    ├─────────────────────────────────────────────────────────────────────────────┤
    │ ☁️ SD Card: 18 folders (70 files)  |  💾 Pool: 3 files (7 MB) | 🎬 Session: 1│
    ├─────────────────────────────────────────────────────────────────────────────┤
    │ ▼ 📁 00000034/ [LATEST SESSION] (2 files • 4.8 MB)                          │
    │   ├── 00000001.MF4    2.4 MB   10:24:10   🎬 IN SESSION   (Green Check)     │
    │   └── 00000002.MF4    2.4 MB   10:24:20   💾 IN POOL      (Blue Check)      │
    │                                                                             │
    │ ▼ 📁 00000033/ [PRE-RESTART DRIVE] (1 file • 2.4 MB)                        │
    │   └── 00000001.MF4    2.4 MB   10:23:50   🎬 IN SESSION   (Green Check)     │
    │                                                                             │
    │ ▶ 📁 00000032/ [ROLLING SCOPE] (1 file • 2.4 MB)                            │
    │   └── 00000001.MF4    2.4 MB   10:15:00   ☁️ REMOTE ONLY  (Cloud Icon)      │
    └─────────────────────────────────────────────────────────────────────────────┘
    ```

  * **OneDrive-Style Status Column & State Machine:**
    | Status State | Visual Badge / Icon | Description & Location |
    | :--- | :--- | :--- |
    | **`REMOTE_ONLY`** | ☁️ Gray Cloud Icon | File exists on CANedge SD card; not yet downloaded to local phone storage. |
    | **`SYNCING`** | ⏳ Blue Spinner / Progress | File is actively being downloaded over Wi-Fi HTTP from logger to staging pool. |
    | **`IN_POOL`** | 💾 Blue / Secondary Checkmark | Downloaded and safely cached in local staging pool (`sessions/canedge_pool/`). |
    | **`IN_SESSION`** | 🎬 Green Check / Filmstrip | Assigned to active/recorded session (`sessions/<session>/can/`) & indexed in `session_timeline.csv`. |

  * **Top-5 Rolling Session Window & Power-Cycle Continuity:**
    * **Folder Numbering:** CANedge creates an 8-digit decimal folder on each power cycle (`00000033/`, `00000034/`).
    * **Vehicle Restart Handling:** If the vehicle stalls or restarts mid-drive, CANedge increments to a new folder. Because the app scans the top 5 directories descending:
      $$\mathcal{W}_{\text{sync}} = \{ D_{(0)}, D_{(1)}, D_{(2)}, D_{(3)}, D_{(4)} \}$$
      chunks generated before and after the restart are both ingested seamlessly without losing pre-restart data.
    * **Collision Prevention:** Local files prepend folder numbers (`00000033_00000001.MF4`, `00000034_00000001.MF4`).

  * **Multi-Tier Storage Management Policy:**
    | Storage Tier | Location | Cleanup Mechanism | Rules & Safeguards |
    | :--- | :--- | :--- | :--- |
    | **CANedge SD Card** | `/LOG/<DEVICE_ID>/` | Firmware Cyclic Logging (`"cyclic": 1`) | Automatic FIFO directory deletion when SD fills up. No risk of Wi-Fi filesystem corruption. |
    | **Android Staging Pool** | `sessions/canedge_pool/` | Rolling LRU Pruning | 1. Files from folders outside top 5 are automatically pruned.<br>2. Pool size capped at 300 MB.<br>3. Manual "Prune Pool" button in Explorer. |
    | **Permanent Sessions** | `sessions/<session>/can/` | User / Script Managed | Preserved permanently until user deletes session or exports via `sync_and_process_logs.bat`. |

  * **Implementation Steps & Scope:**
    1. **Data Model (`CanedgeUnifiedFileItem.kt`):** Define `CanedgeFileStatus` enum and UI wrapper combining remote metadata, local file references, and download progress.
    2. **Repository Top-5 Window (`CanedgeRepository.kt`):** Implement `listRecentSessionMf4Files(device, maxFolders = 5)` to query only the 5 latest directories descending.
    3. **Ingestion Manager Integration (`CanedgeIngestionManager.kt`):**
       - Route downloads directly to persistent staging cache `sessions/canedge_pool/`.
       - Expose reactive `unifiedFiles: StateFlow<List<CanedgeUnifiedFileItem>>`.
       - Implement `pruneStagingPool()` to enforce 300 MB cap and drop files outside top 5 folders.
       - Implement session window linker to copy matching chunks into `sessions/<session>/can/`.
    4. **Unified UI Dialog (`CanedgeDashboardCard.kt` / `CanedgeFileExplorerDialog.kt`):**
       - Replace the three separate dialogs with a single accordion tree view.
       - Render folder headers with summary badges (`[2 files • 4.8 MB]`, `LATEST`).
       - Render file rows with size, timestamp, and OneDrive-style status badges.
       - Include action buttons for "Sync Now", "Prune Pool", and "Close".

### 2.2 Autonomous Ingestion with Deferred Session Staging & Prioritization
* **Philosophy:** Real-time CAN bus logging is physically handled by the CANedge logger hardware onto its internal SD card with zero risk of frame drops. The Android phone's real-time priority during drive recording is **Radar (3.125 Mbps UART)** and **Camera (H.264 Video Encoding)**.
* **Feature Requirement:**
  * **Deferred Sync During Active Recording:**
    * During active recording, high-volume Wi-Fi copying is **deferred or paused** to guarantee 100% CPU and network bandwidth for Radar and Video.
    * CANedge sync operates actively when idle, steadily building the local staging pool (`sessions/canedge_pool/`).
  * **Post-Recording Staging Finalizer:**
    * When the user taps **STOP Recording**, RoadSense finalizes CAN logs:
      1. Pulls any remaining closed chunks from the drive into `canedge_pool/`.
      2. Selects all chunks matching the drive time window $[T_{\text{start}}, T_{\text{stop}}]$ and copies them into `sessions/<session>/can/`.
      3. Back-calculates the physical recording monotonic timestamps:
         $$\text{chunkMonotonicNs} = T_{\text{session\_start\_mono}} + (T_{\text{chunk\_written}} - 10\text{s} - T_{\text{session\_start\_wall}}) \times 10^6$$
      4. Logs each chunk into `session_timeline.csv` anchored at $T \approx 0\text{s}$ (synchronous with the very first radar frame and video packet) instead of the delayed download arrival time!
  * **Intuitive Planned vs Synced UI Status Bar:**
    * Replace confusing aggregate totals (`ON DEVICE: 88` vs `SYNCED: 24`) with an intuitive numerical ratio:
      $$\mathbf{24 / 26\text{ Synced}}$$
    * Accompanied by a clean horizontal fill bar showing percentage progress.
    * Remove search emoji icons (`🔍`) from small cockpit cards for clean, professional automotive telemetry aesthetics.

---

## 3. General UI & Performance Optimizations

### 3.1 Background Processing & Log Extraction Automation
* Integrate visual status indicators for ADB automated log synchronization and visualizer pipelines directly into the developer tools card.

### 3.2 GPS / Radar Dynamic Track Overlay on Video
* Optional visual preview overlay projecting decoded radar bounding boxes and tracks directly onto the camera preview surface with microsecond alignment using shutter timestamps.

---

## 4. CAN Post-Processing, Viewing Tools & In-App Signal Parsing

### 4.1 Ecosystem Tools to Open & View MF4 Files Directly
Automotive engineers have several powerful tools to inspect, graph, and analyze `.MF4` files without manual programming:
1. **Vector vSignalyzer 17.0 (Installed on PC):**
   * Path: `C:\Program Files\Vector vSignalyzer 17.0`
   * Natively opens `.MF4` files directly. Supports associating vehicle `.DBC` databases, plotting multi-channel time-series graphs, calculating FFTs, and exporting to CSV/MATLAB/ASC.
2. **`asammdf` Desktop GUI:**
   * Open-source Python tool (`pip install asammdf[gui]`). Provides an intuitive UI to open MF4 files, inspect raw CAN frames, drag-and-drop DBC signals onto synchronized waveform plots, and export to BUSMASTER `.log`, Vector `.asc`, or CSV.
3. **BUSMASTER (v3.2.2 - Installed on PC):**
   * Path: `C:\Program Files (x86)\BUSMASTER_v3.2.1`
   * Opens ASCII `.log` files natively for CAN bus playback, signal plotting, and DBC filtering.
4. **PlotJuggler:**
   * High-speed, lightweight desktop visualizer for multi-sensor time-series. Excellent for overlaying vehicle speed curves directly against radar obstacle distance curves.

---

### 4.2 Automated PC Pipeline Converter (`sync_and_process_logs.bat`)
* **Problem:** Manually transferring and stitching dozens of 10-second MF4 split files is tedious.
* **Feature Requirement:**
  * Enhance `tools/sync_and_process_sessions.py` (invoked via `sync_and_process_logs.bat`) with an automated CAN processor:
    1. **Stitching:** Reads all split `.MF4` files from `sessions/<session>/can/` in chronological order.
    2. **BUSMASTER Export:** Generates a unified, human-readable **`session_busmaster.log`** matching the exact 7-column format:
       ```text
       ***BUSMASTER Ver 3.2.2***
       ***PROTOCOL CAN***
       ...
       ***<Time><Tx/Rx><Channel><CAN ID><Type><DLC><DataBytes>***
       12:41:13:4948 Tx 1 0x600 s 8 00 01 00 01 FF B8 00 00 
       12:41:13:4978 Rx 1 0x316 s 8 3F 41 F4 00 32 08 FA 22 
       ```
    3. **Consolidated MF4:** Optionally merges chunks into a single `session_can_merged.mf4` using `asammdf`.
    4. **Timeline Alignment:** Generates `can_signals.json` aligned microsecond-for-microsecond with `session_timeline.csv` and video frame timestamps.

---

### 4.3 Pure Java/Kotlin In-App MF4 Parser & Signal Telemetry
* **Can we parse CANedge MF4 on Android in pure Kotlin? YES!**
* **Reverse-Engineered Fixed-Width Stride (36 Bytes):**
  * CANedge writes a deterministic variant of ASAM MDF v4.10 (`UnFinMF `).
  * Data records start at offset `14632` and repeat with an exact **36-byte stride**:
    ```text
    ┌──────────────┬──────────────┬───────────────────────────────┬────────────────────────┐
    │ Rec ID (4B)  │ Timestamp    │ CAN ID / Channel Metadata     │ CAN Payload Data       │
    │ uint32 = 1   │ uint64 (ns)  │ 16 Bytes (ID, Flags, DLC)     │ 8 Bytes Raw Payload    │
    └──────────────┴──────────────┴───────────────────────────────┴────────────────────────┘
    ```
* **Pure Kotlin DBC Signal Extraction:**
  * By reading the 36-byte records directly from `can/*.MF4` using `java.nio.ByteBuffer`, a lightweight Kotlin class (`CanedgeMf4Reader.kt`) can extract raw CAN frames without any native C++ or Python dependencies!
  * With a lightweight DBC bit-unpacking routine:
    $$\text{PhysicalValue} = (\text{RawBits} \times \text{Scale}) + \text{Offset}$$
  * Key signals can be extracted on the phone:
    * **Vehicle Speed** (e.g. `0x316` / Wheel Speed) $\to \text{km/h}$
    * **Steering Wheel Angle** $\to \text{degrees}$
    * **Brake Switch / Throttle Position** $\to \%$
    * **Yaw Rate / Longitudinal Acceleration** $\to \text{deg/s}, \text{m/s}^2$

---

### 4.4 In-App Telemetry & Radar-CAN Fusion Graphing
* **Feature Requirement:**
  * Add a **"CAN Telemetry"** card / tab to RoadSense:
    * **Live/Playback Time-Series Chart:** Plots vehicle speed as a dynamic line graph beside the radar track list.
    * **Ego-Motion Compensation for Radar:** Uses the decoded vehicle speed to differentiate between truly stationary roadside objects and moving vehicles ahead.
    * **Driver Reaction Analysis:** Visualizes brake activation timing relative to radar forward collision warnings (TTC - Time To Collision).

---

## 5. FUSION_STEPS — Radar-Camera Spatial Calibration & Multimodal ADAS Fusion

> **Reference Spec:** See full theoretical, mathematical, and keystone formulation in [`intel/Sensor fusion basics.md`](intel/Sensor%20fusion%20basics.md).

### 5.1 Strategic Architecture & The 3 Critical Safeguards
1. **Radar Ground Truth:** TI AWR1843 mmWave radar provides absolute metric range ($Y_r$) and radial Doppler velocity ($V_{\text{doppler}}$) immune to glare, shadows, and darkness. The camera provides dense semantic classification and 2D bounding boxes.
2. **Field-Deployable Calibration (Under 60 Seconds):** Traditional lab checkerboards and laser alignment cannot be required every time the phone mount is adjusted. RoadSense employs a **Keystone HUD** and **Target Pin & Snap** interaction.
3. **Flat-Earth Road-Plane Anchor ($Z_{\text{road}} \equiv 0$):** Due to the coarse elevation resolution of the standard AWR1843 antenna layout ($\approx 58^\circ$), road obstacles and vehicle bounding boxes are anchored to the ground plane to prevent false vertical floating.

---

### 5.2 Phase 1: Spatial Projection Engine & Keystone Calibration (Immediate Priority) [COMPLETED]
* **Status:** Implemented. 2D planar radar forward projection engine (`SpatialProjectionEngine.kt`), Camera2 intrinsics extraction (`CameraIntrinsicsProvider.kt`), closed-form reverse solver for real-time drag alignment over parked target vehicle, 100% GUI-adjustable 6-DOF vehicle extrinsics (`CalibrationParameters.kt`), dedicated `CameraCalibrationCard.kt`, `QuickNudgeBar.kt`, and edge-to-edge `FullscreenCalibrationStudio.kt`. Persists to `radar_camera_calib.json` via `CalibrationStorageManager.kt`. Unit tests in `SpatialProjectionEngineTest.kt`.
* **Pinhole Camera Intrinsics ($K$):**
  * Automatically extracted via Android Camera2 `CameraCharacteristics.LENS_INTRINSIC_CALIBRATION` or calculated from sensor active array and HFOV:
    $$f_{\text{pixels}} = \frac{W_{\text{pixels}}}{2 \cdot \tan(\text{HFOV} / 2)}, \quad c_x = \frac{W}{2}, \quad c_y = \frac{H}{2}$$
* **6-DOF Extrinsic Rigid Transformation ($[\mathbf{R} \mid \mathbf{T}]$):**
  $$\mathbf{P}_c = \mathbf{R} \cdot \mathbf{P}_r + \mathbf{T}$$
  * $\mathbf{T} = [\Delta X, \Delta Y, \Delta Z]^T$ (lateral clamp offset $\approx 0.0\text{m}$, longitudinal setback $\approx 1.8\text{m}$, bumper-to-windshield height $\approx 1.0\text{m}$).
  * $\mathbf{R} = \mathbf{R}_x(\theta) \cdot \mathbf{R}_y(\psi) \cdot \mathbf{R}_z(\phi)$ (pitch tilt $\theta$, heading yaw $\psi$, mount roll $\phi$).
* **Screen Projection Equation:**
  $$u = f_x \frac{X_c}{Z_c} + c_x, \quad v = f_y \frac{Y_c}{Z_c} + c_y$$
* **Interactive Calibration UX:**
  * **Proposal 3 (Keystone HUD):** Sliders and $\pm 0.1^\circ$ nudge buttons for Pitch (horizon), Yaw (boresight), Roll, Height, and Setback.
  * **Proposal 1 (Target Pin & Snap):** Floating radar reticle at target distance (e.g. parked car at $10.2\text{m}$). Tester drags reticle onto vehicle bumper; solver auto-calculates $\Delta \theta$ and $\Delta \psi$.
  * **Persistence:** Stored in `calibration/radar_camera_calib.json` with hardware mount presets.

---

### 5.3 Phase 2: Live Viewfinder Fusion & ADAS HUD Overlay
* **Doppler-Aware Point Cloud Rendering:**
  * Real-time 20 Hz projection onto active `TextureView` via Compose `Canvas`.
  * Velocity color-coding: **Cyan** (stationary road furniture), **Green** (receding traffic), **Amber/Red** (closing/approaching hazards).
  * Transparency modulated by radar SNR.
* **3D Perspective Obstacle Bounding Boxes:**
  * For TI EKF tracks (TLV Type 7), project perspective 3D cuboids or road contact footprints.
  * Floating telemetry tag: `ID #3 | 18.4 m | -28 km/h | TTC: 1.6s ⚠️`.
* **Forward Collision Warning (FCW):**
  * Real-time Time-to-Collision ($\text{TTC} = Y / |V_r|$). Auditory beep and visual flashing border when $\text{TTC} < 2.0\text{ s}$.

---

### 5.4 Phase 3: Semantic AI Association & Deep Fusion (Advanced)
* **On-Device 2D Detection:** Lightweight YOLOv8-nano running via TFLite / NNAPI for vehicle, two-wheeler, and pedestrian bounding boxes.
* **IoU & Mahalanobis Distance Gating:** Associating 2D vision detections with 3D radar tracks.
* **Result:** High-confidence multimodal objects where the camera supplies the semantic label and the radar supplies exact metric depth and velocity.

---

### 5.5 Automated Radar-Camera Pitch Calibration & Dynamic Stabilization via IMU [DEFERRED TO FUTURE]
* **Status:** Deferred to future phase. Baseline timing audit confirmed cross-sensor proximity is $< 3.0\text{ ms}$ ($< 5\text{ cm}$ spatial lag at $60\text{ km/h}$), providing the exact temporal fidelity needed for real-time attitude compensation without phase distortion.
* **Reference Document:** Full theoretical derivation, formulas, and blueprint in [`intel/Implementations/Sensors/RADAR_PITCH_CALIBRATION_VIA_IMU.md`](intel/Implementations/Sensors/RADAR_PITCH_CALIBRATION_VIA_IMU.md).
* **Motivation:**
  * Pitch tilt angle ($\theta$) is the most critical and sensitive extrinsic parameter. A $1.0^\circ$ pitch error creates a $\approx 28\text{ px}$ vertical shift on 1080p and a $0.87\text{ m}$ height error at $50\text{ m}$ forward range.
  * During aggressive braking or acceleration, motorcycle and automotive suspension induces $\pm 1.5^\circ \text{ to } \pm 4.0^\circ$ of pitch swing. Uncompensated, this causes radar target bounding boxes and synthetic horizon lines to jump up/down by 40–110 pixels on the phone screen.
* **Feature Roadmap & Technical Implementation:**
  1. **One-Tap Level Ground Calibration:**
     * When parked on flat ground, query `Sensor.TYPE_GRAVITY` and 100 Hz `Sensor.TYPE_ACCELEROMETER`.
     * Closed-form inclination angle:
       $$\theta_{\text{mount}} = \arctan2(-g_z, \sqrt{g_x^2 + g_y^2})$$
       (rear camera optical boresight is $-Z_{\text{phone}}$).
     * 100-sample averaging achieves $\pm 0.03^\circ$ accuracy ($< 1\text{ px}$ error) with a single tap, eliminating manual slider adjustment.
  2. **Dynamic In-Drive Attitude & Pitch De-Warping (`SpatialProjectionEngine`):**
     * Query the high-rate 100 Hz IMU orientation quaternion ($\mathbf{q} = [q_w, q_x, q_y, q_z]$) nearest to the incoming camera frame ($|t_{\text{cam}} - t_{\text{imu}}| < 5\text{ ms}$).
     * Extract dynamic chassis pitch deviation from baseline:
       $$\Delta \theta(t) = \theta_{\text{attitude}}(t) - \theta_{\text{baseline}}$$
     * Apply real-time rotational compensation inside `SpatialProjectionEngine.project2DRadarToScreen()`:
       $$\theta_{\text{effective}}(t) = \theta_{\text{calibrated}} + \Delta \theta(t)$$
     * Prevents radar reticles, road footprints, and lollipops from detaching from target vehicle bumpers during braking nose-dive or acceleration squat.
  3. **Synthetic Horizon Line Stabilization:**
     * Project the true astronomical and road horizon onto the camera viewfinder using the IMU gravity vector.
     * Keeps driver focus aligned with road plane regardless of vehicle roll or pitch changes.
  4. **Mount Slippage & Health Monitoring:**
     * Detects when the windshield phone mount slips or vibrates loose over potholes, offering a one-tap `[Auto Re-align]` HUD banner when stopped at traffic lights.

---

## 6. Centralized App-State & Sensor Attachment Registry Architecture [BACKLOG]
* **Motivation:**
  * Currently, sensor attachment states (Radar USB connected, Camera permission/stream open, CANedge Wi-Fi reachable, GNSS active, IMU streaming) are managed independently across disparate controllers.
  * When a sensor is physically unplugged or intentionally disabled by the user, downstream calculations (like cross-sensor sync deltas or projection matrix solvers) must not produce false-positive errors or crash.
* **Architectural Blueprint:**
  * **Location:** `com.bajajauto.roadsense.state` (or `com.bajajauto.roadsense.sensors.registry`).
  * **Core State Container (`RoadSenseAppState.kt`):**
    * Single source of truth holding reactive `StateFlow<SensorPresenceMap>`:
      ```kotlin
      data class SensorPresence(
          val isHardwareAttached: Boolean,
          val isStreamActive: Boolean,
          val lastHeartbeatElapsedNs: Long,
          val effectiveHz: Float,
          val faultState: SensorFaultState
      )
      ```
    * Broadcasts unified sensor connectivity events across all modules.
    * Allows any background processor (e.g. `CrossSensorSyncAssociator`, `SpatialProjectionEngine`, `SessionManager`) to safely query `appState.isAttached(SensorType.RADAR)` before attempting cross-sensor calculations.

---

## 7. Vision 3D Perception: Pitch Disturbance Detection, IMU Filtering & Dynamic Ray Re-projection [BACKLOG]

### 7.1 Problem Definition: Pitch Bounce Sensitivity in Monocular Ground Ray Projection
* **Monocular Ground Projection Formulation:**
  In monocular camera ground plane projection ([`GroundPlaneProjector`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/vision/geometry/ground_plane_projector.py)), distance along the vehicle forward axis ($+X$) is derived from the bounding box bottom-center pixel coordinate ($y_{\text{bottom}}$):
  $$X_{\text{fwd}} = \frac{h_{\text{camera}}}{\tan(\theta_{\text{pitch}} + \phi_{\text{ray}})}$$
  where $\theta_{\text{pitch}}$ is the nominal camera pitch angle and $\phi_{\text{ray}} = \arctan\left(\frac{y_{\text{bottom}} - c_y}{f_y}\right)$.
* **Quadratic Sensitivity Derivative:**
  The sensitivity of metric ground distance with respect to camera pitch is quadratic with distance:
  $$\frac{dX}{d\theta_{\text{pitch}}} = -\frac{h_{\text{camera}}}{\sin^2(\theta_{\text{pitch}} + \phi_{\text{ray}})} \approx -\frac{X^2}{h_{\text{camera}}}$$
* **Numerical Impact on Real Drives:**
  For our camera setup ($h_{\text{camera}} = 1.35\text{ m}$ at range $X = 25\text{ m}$):
  $$\frac{dX}{d\theta} \approx -\frac{25^2}{1.35} \approx -463\text{ m/rad} \implies \mathbf{-8.1\text{ meters per degree of pitch!}}$$
  When the vehicle traverses a speed bump, pothole, road expansion joint, or undergoes hard braking nose-dive:
  1. The suspension oscillates in pitch at its natural frequency ($1.5 - 3.0\text{ Hz}$).
  2. A momentary **$0.3^\circ - 0.5^\circ$ pitch swing** shifts the projected ground contact point by **$2.5 - 4.0\text{ meters}$**.
  3. Over a single video frame ($\Delta t = 0.033\text{ s}$ at 30 FPS), this artificial displacement appears as an instantaneous velocity spike:
     $$v_{x,\text{artifact}} = \frac{\Delta X}{\Delta t} \approx \frac{2.5\text{ to } 4.0\text{ m}}{0.033\text{ s}} = \mathbf{75 \text{ to } 120\text{ m/s} \ (270 \text{ to } 430\text{ km/h})!}$$
  4. Evaluating $\arctan2(v_y, v_x)$ on this $100\text{ m/s}$ spike violently flips target vehicle heading between $0^\circ$ and $180^\circ$ or produces diagonal orientations.

---

### 7.2 Detection Methods for Pitch Disturbances

#### Method A: Direct CAN Bus Chassis Gyro Pitch-Rate & Z-Acceleration Gating (Hardware Trigger)
* **Telemetry Sourcing:**
  Vehicle Powertrain CAN `/vehicle/telemetry` already logs 50–100 Hz chassis sensor dynamics:
  - `pitch_rate_radps` ($\omega_{\text{pitch}}$ from ESC / cluster IMU)
  - `accel_avg_mps2` / `lin_az` ($a_z$ vertical chassis acceleration)
* **Nominal vs Transient Signatures in Log Audits (`session_20261023_111120`):**
  - Nominal flat road pitch rate: $|\omega_{\text{pitch}}| \le 0.025\text{ rad/s}$ ($1.4^\circ/\text{s}$).
  - Speed bump / pothole peak pitch rate: $|\omega_{\text{pitch}}| \approx 0.30 - 0.65\text{ rad/s}$ ($17^\circ - 37^\circ/\text{s}$).
* **Detection Rule:**
  $$\text{is\_pitch\_event} = (|\omega_{\text{pitch}}| > 0.12\text{ rad/s}) \lor (|a_z - 9.81| > 2.5\text{ m/s}^2)$$
* **Advantage:** Fires at $t = 0$ (the exact millisecond the tire strikes the bump, prior to visual projection corruption). Zero image processing compute.

#### Method B: Multi-Track Correlated Range Shift (Vision-Intrinsic Co-Movement Signature)
* **Physical Principle:** Independent obstacles in traffic move on separate trajectories (e.g. a car 10m ahead, a bus 35m ahead, and a parked motorcycle).
* **Anomalous Co-movement:** When the host vehicle pitches, **ALL** obstacles in the camera FOV jump simultaneously in lockstep, with depth jumps scaled quadratically by distance:
  $$\frac{\Delta X_i}{X_i^2} \approx -\frac{\Delta \theta_{\text{pitch}}}{h_{\text{camera}}}$$
* **Detection Algorithm:**
  1. For all active tracks $i \in \{1, \dots, N\}$ with $N \ge 2$, compute normalized delta:
     $$\kappa_i = \frac{X_{i, k} - X_{i, k-1}}{X_{i, k}^2}$$
  2. Compute median normalized curvature shift:
     $$\kappa_{\text{median}} = \text{median}(\kappa_1, \dots, \kappa_N)$$
  3. If $|\kappa_{\text{median}}| > 0.003\text{ m}^{-1}$ and consistency ratio $\frac{|\{i \mid \text{sign}(\kappa_i) = \text{sign}(\kappa_{\text{median}})\}|}{N} \ge 0.75$:
     $\rightarrow$ Mathematically guaranteed to be ego camera pitch bounce.

#### Method C: Kinematic Longitudinal Acceleration Gating ($|a_x| > a_{\text{max}}$)
* **Physical Principle:** Automotive friction limits clamp maximum acceleration to $a_{\text{max}} \approx 8\text{ m/s}^2$ ($0.8\text{ g}$) and emergency braking to $a_{\text{brake}} \approx 12\text{ m/s}^2$ ($1.2\text{ g}$).
* **Detection Rule:**
  $$a_{x,\text{apparent}} = \left|\frac{v_{x, k} - v_{x, k-1}}{\Delta t}\right|$$
  If $a_{x,\text{apparent}} > 15.0\text{ m/s}^2$ ($1.5\text{ g}$), the measurement is physically impossible for a road vehicle and flagged as a ground contact projection artifact.

#### Method D: Visual Horizon / Vanishing Line Optical Flow Tracking
* **Physical Principle:** Pitch rotation displaces the true road vanishing line vertically:
  $$\Delta y_{\text{horizon}} = f_y \cdot \Delta \theta_{\text{pitch}}$$
* **Detection Rule:** Optical flow tracking on high-elevation distant background patches ($> 50\text{ m}$). A vertical shift $> 3\text{ px}$ in 1–2 frames flags a camera pitch transient.

---

### 7.3 Mitigation Actions & Algorithmic Handling

1. **Orientation Freeze & State Latching:**
   - When a pitch disturbance is flagged for frame $k$:
     - Suppress raw $\arctan2(v_y, v_x)$ evaluation.
     - Propagate heading strictly using the host vehicle turning model:
       $$\psi_k = \psi_{k-1} - \omega_{\text{ego}} \Delta t$$
     - Maintain freeze for a debounce window of 3–5 frames ($\approx 150\text{ ms}$, duration of suspension rebound).
2. **Sliding Window Outlier Exclusion:**
   - Discard the corrupted $(t_k, X_k, Y_k)$ point from the velocity estimation window `hist` to prevent corrupted finite-difference velocities across subsequent frames.
3. **Dynamic Pitch Invariant Ground Ray Projection (Full Geometric Solution):**
   - Continuously integrate complementary-filtered pitch rate into `GroundPlaneProjector`:
     $$\theta_{\text{pitch}}(t) = \theta_{\text{nominal}} + \int \omega_{\text{pitch}} dt$$
   - Eliminates metric range jumps entirely, preserving true 3D obstacle distance throughout speed bumps and potholes.

---

## 8. Vehicle IMU 3D Mounting Misalignment, Cross-Axis Coupling & Calibration Routines

### 8.1 Physical Origin of Straight-Line Yaw Rate Fluctuation
During straight-line highway and arterial travel (where true heading is constant and true yaw rate $\omega_{\text{yaw, true}} \approx 0$), measured chassis yaw rate can still display significant continuous fluctuations ($\pm 0.02\text{ to } \pm 0.04\text{ rad/s}$, equivalent to $\pm 1.1^\circ/\text{s} \text{ to } \pm 2.3^\circ/\text{s}$).

This phenomenon occurs because the physical IMU / ESC sensor cluster is rarely mounted with mathematical perfection relative to the vehicle's structural orthogonal axes (ISO FLU: Forward, Left, Up):

```
          Vehicle Body Frame (FLU)                    IMU Physical Sensor Frame
               +Z (Up)                                     +Z_imu
                  |                                           /
                  |                                          / (pitch tilt β)
                  +------> +X (Forward)                     +------> +X_imu
                 /                                         /
                / (roll tilt α)                           / (yaw tilt γ)
              +Y (Left)                                 +Y_imu
```

Due to the uncalibrated 3D rotation matrix $R_{\text{IMU}\to\text{Body}}(\alpha, \beta, \gamma)$:
$$\vec{\omega}_{\text{measured}} = R_{\text{IMU}\to\text{Body}}^T \vec{\omega}_{\text{chassis}} + \vec{b}_{\text{gyro}}$$

When driving on a straight but real road:
1. **Road Camber & Suspension Roll:** Vehicle rolls slightly over road slope and potholes ($\omega_{\text{roll}} \neq 0$).
2. **Acceleration / Braking Pitch:** Longitudinal throttle and brake inputs cause chassis squat and dive ($\omega_{\text{pitch}} \neq 0$).
3. **Cross-Axis Leakage:** Due to mounting angles $\alpha$ and $\beta$, the measured $Z$-gyro signal picks up roll and pitch rates:
   $$\omega_{\text{yaw, meas}} \approx \omega_{\text{yaw, true}} + \sin(\beta_{\text{pitch}}) \cdot \omega_{\text{roll}} - \sin(\alpha_{\text{roll}}) \cdot \omega_{\text{pitch}} + b_z$$

Even with zero vehicle steering ($\omega_{\text{yaw, true}} = 0$), every suspension bounce, road camber fluctuation, or throttle tip-in projects into the yaw gyro channel.

---

### 8.2 Standard Automotive IMU Calibration Routines

In production vehicle dynamics and ADAS integration, mounting misalignments are eliminated via a multi-stage factory and service calibration procedure:

#### Stage 1: Flat-Road Static Leveling (Pitch & Roll Calibration)
* **Pre-condition:** Vehicle parked on a certified flat, horizontal alignment bay, stationary with engine idling or off ($v = 0$).
* **Principle:** In a static state, the accelerometer measures purely the Earth's gravity vector $\vec{g} = [0, 0, -9.81\text{ m/s}^2]^T$.
* **Calibration Equations:**
  $$\alpha_{\text{roll}} = \arcsin\left(\frac{a_y}{g}\right), \quad \beta_{\text{pitch}} = \arctan\left(-\frac{a_x}{\sqrt{a_y^2 + a_z^2}}\right)$$
  $$\vec{b}_{\text{gyro}} = \frac{1}{N} \sum_{k=1}^N \vec{\omega}_k \quad (\text{static zero-rate bias})$$
* **Outcome:** Calibrates out static pitch and roll mounting offsets and nulls baseline sensor drift.

#### Stage 2: Slope / Incline Static Calibration (Yaw-Axis Verification)
* **Pre-condition:** Vehicle parked on a ramp with known grade / slope ($\theta_{\text{slope}}$).
* **Principle:** Re-evaluating the gravity decomposition under inclined orientation isolates the remaining orthogonal yaw mounting angle $\gamma_{\text{yaw}}$.

#### Stage 3: Dynamic Straight-Line Driving Calibration (Full Matrix Decoupling)
* **Pre-condition:** Driving on a straight road segment at moderate constant speed ($30\text{--}60\text{ km/h}$) with valid GNSS lock and zero steering angle ($\delta_{\text{steer}} = 0$).
* **Principle:** 
  * GNSS heading differential $\Delta \text{bearing} = 0$, and left/right wheel speed difference $\Delta v_{\text{wheel}} = 0$, guaranteeing $\omega_{\text{yaw, true}} = 0$.
  * Any non-zero measured yaw rate correlated with suspension vertical/lateral excitation is isolated via least-squares regression to solve the off-diagonal cross-axis coupling terms:
    $$\min_{R} \sum_k \|\vec{\omega}_{\text{meas}, k} - R^T \vec{\omega}_{\text{true}, k}\|^2$$
* **Outcome:** Establishes the full $3 \times 3$ mounting orthogonalization matrix $R_{\text{IMU}\to\text{Body}}$ stored in vehicle non-volatile memory.

---

### 8.3 Software Mitigation in Perception Pipeline When Calibration is Missing
On vehicles or logging sessions where factory calibration has not been performed:
1. **Zero-Phase Low-Pass Filtering:** Attenuates high-frequency roll/pitch suspension bounce ($>2\text{--}3\text{ Hz}$) before yaw rate enters kinematics.
2. **Continuous Soft-Knee Deadband:** Suppresses residual cross-axis leakage below $0.025\text{ rad/s}$ ($~1.4^\circ/\text{s}$) during straight-line travel without discontinuous step transitions.
3. **GNSS / Vision Straight-Line Sanity Check:** In future multi-sensor fusion, force $\omega_{\text{ego}} = 0$ when road lane boundaries remain parallel and wheel speed differential is zero.

---

## 9. System Reliability, Field UX, Capability & Research Audit Backlog (Nov 2026)

> **Master Roadmap Reference:** [`intel/Implementations/08_HANDOVER_AND_DOCS/109_plan_reliability_ux_soak_and_pitch_master_roadmap.md`](intel/Implementations/08_HANDOVER_AND_DOCS/109_plan_reliability_ux_soak_and_pitch_master_roadmap.md)  
> **Branch:** `Overhaul` (executed tier-by-tier, starting with Plan `110`)

### 9.1 Critical Reliability & Crash-Safety Gaps `[COMPLETED — TIER 1 / Commit f64d08d]`
1. **Foreground Service & Background Survival (`AndroidManifest.xml`, `RecordingForegroundService.kt`):**
   - Declare `FOREGROUND_SERVICE` (`camera | location | connectedDevice | dataSync`), `POST_NOTIFICATIONS`, `WAKE_LOCK`, dynamic runtime permission type mask, partial `WakeLock`, and ongoing notification with Stop action so recording survives Home/Power/calls on Samsung One UI.
2. **Protected Single-File `MediaRecorder`, `StatFs` Disk Guard & Emergency Crash Flush (`CameraEngine.kt`, `StorageGuard.kt`, `CrashRecoveryHandler.kt`):**
   - Keep single `camera_video.mp4` (avoid multi-part PC stitching complexity); wire `MediaRecorder.OnErrorListener` & `OnInfoListener`; enforce `1.5 GB` amber warning and `< 500 MB` graceful auto-stop so `moov` finalizes cleanly; install `Thread.setDefaultUncaughtExceptionHandler` bounded flush hook.
3. **USB Hot-Plug Detach & Auto-Recovery (`RadarConnectionManager.kt`):**
   - Register `ACTION_USB_DEVICE_DETACHED` and `ACTION_USB_DEVICE_ATTACHED` receivers alongside `RadarConnectionState.Reconnecting` so brief vibration disconnects recover automatically into the active session without manual re-scan.
4. **Thermal Throttling Monitor (`ThermalMonitor.kt`, `LiveMetricsBar.kt`):**
   - Monitor `PowerManager.addThermalStatusListener` (API 29+) + battery temperature fallback, logging thermal shifts to `session_timeline.csv` and displaying `THRM` (`AMBER`) / `HOT!` (`RED`) alerts directly in the Canvas HUD (warn + log only).
5. **`SessionSyncAuditor` Parity Fixes (`SessionSyncAuditor.kt`, `SessionInfo.kt`):**
   - Auto-detect `200 Hz` IMU vs legacy `100 Hz`, adaptively infer Radar cadence (`10–60 Hz`, supporting `45 ms` / `50 ms` DSP builds), and serialize `sequenceDrops`, `salvagedFrames`, and interval percentiles inside `"radar"` in `session_metadata.json`.
6. **Option A Static Hardware Road AE (`CameraEngine.kt`):**
   - Delete dead `startLuminanceAnalyzerLegacyDisabled()` `getBitmap()` stub; apply static hardware `CONTROL_AE_REGIONS` restricted to the lower 65% road zone once on open/toggle (`AUTO_ROAD` vs `FULL_MATRIX`) — **0% CPU, 0% GPU, 0 dynamic `setRepeatingRequest()` calls mid-drive**.

### 9.2 UI/UX & Field Usability Improvements
1. **One-Tap On-Screen Event Bookmarking (`EVENT_MARKER`) `[COMPLETED — TIER 2 / Commit 27593a9]`:**
   - Dedicated thumb 4-way swipe bookmark button across regular cockpit bar, SBS Fullscreen, and Camera Fullscreen (`EVENT`, `CUT_IN`, `BRAKE`, `FALSE_ALARM`, `BUMP`) written into `session_timeline.csv` and exported to Foxglove `/events` + `/diagnostics/logs`. *(Physical volume keys stay standard to prevent mount shake.)*
2. **Eyes-Free Audio Health Alerts `[BACKLOG — DEFERRED]`:**
   - Lightweight `ToneGenerator` chimes on `REC` start/stop, bookmark tap, radar detach, camera error, thermal severe, and low storage with persistent mute toggle.
3. **Pre-Drive Mount-Slippage Canary & Static Pitch Check `[BACKLOG]`:**
   - Compare stationary live IMU pitch at session start against calibrated baseline (`radar_camera_calib.json`) and surface an HUD warning if $|\theta_{\text{live}} - \theta_{\text{calib}}| > 0.5^\circ$ before starting a long drive.
4. **Structured Session Metadata Tagging `[COMPLETED — TIER 2 / Commit 27593a9]`:**
   - Quick selector stamping `vehicleId`, `dspFirmwareBuild`, `mountType`, `lightingCondition`, and notes into `session_metadata.json` for automated A/B PC grouping.
5. **Pre-Drive Preflight Checklist & Codebase Hygiene `[COMPLETED — TIER 2 / Commit 27593a9]`:**
   - Clickable `IDLE` zero-scroll landscape preflight modal (5 sensor pills + storage + battery + thermal + warmup) and cleanup of dead placeholder files (`AcquisitionPlaceholder.kt`, `RecordingPlaceholder.kt`, `AutoFitTextureView.kt`).

### 9.3 Capability Additions
1. **On-Device Quick-Peek CAN Diagnostics `[BACKLOG]`:**
   - Pure-Kotlin 36-byte stride reader on staged `.MF4` chunks to verify live CAN frame rate, vehicle speed, and bus-off/error flags inside the Android `CAN` pill and embed DBC/VIN fingerprints in metadata.
2. **Automated Long-Duration Soak & Reliability Harness `[COMPLETED — TIER 3 / Plan 112]`:**
   - Unattended Wired/Wireless ADB soak runner (`scripts/run_soak_test.py`, `scripts/soak_analyzer.py`) polling `dumpsys meminfo`, `gfxinfo`, `thermalservice`, `battery`, and live logcat watermarks, automatically chaining `sync_and_process_sessions.py`, `session_health_check.py`, and `verify_conversion_parity.py` into `soak_report.json` + interactive `soak_report.html` + Web Dashboard card.
3. **Post-Drive Summary Card `[COMPLETED — TIER 2 / Commit 27593a9]`:**
   - Dismissible 10 s auto-dismiss overlay (modeled on `LaunchBuildOverlay.kt`) displayed immediately after stopping recording with duration, sync grade, radar drops/salvaged frames, camera FPS, GNSS lock %, CAN background sync status, thermal peak, and bookmark count.

### 9.4 Open ADAS & Perception Research Gaps
1. **Dynamic Pitch Bounce & Road-Grade Compensation `[PLANNED — TIER 4]`:**
   - High-pass complementary fusion of 200 Hz IMU / CAN `pitch_rate_radps` into per-frame monocular IPM $\theta_{\text{eff}}(t)$ (mitigating quadratic $dX/d\theta \approx -X^2/h$ bump spikes), benchmarked offline in `evaluate_vision_vs_radar.py` before Android integration.
2. **Rolling-Shutter & Exposure-Midpoint Temporal Compensation `[BACKLOG]`:**
   - Model CMOS vertical row readout latency $t(v) = t_0 + \frac{v}{H} t_{\text{readout}} + \frac{t_{\text{exp}}}{2}$ during radar-vision association.
3. **Targetless Multi-DOF Auto-Calibration ($\theta, \psi_{\text{radar}}, h_{\text{cam}}$) `[BACKLOG]`:**
   - Extend `DynamicPitchSolver` to jointly solve pitch, radar squint, and height using stationary clutter + dynamic tracks.
4. **Full Multi-Object Tracking Evaluation (CLEAR MOT / HOTA) & Radar Clutter Attribution `[BACKLOG]`:**
   - Compute `MOTA`, `MOTP`, `IDF1`, ID switches, track fragmentation, and multipath ghost attribution for formal DSP A/B qualification.
5. **Cross-Axis Vehicle IMU Calibration ($3 \times 3$ $R_{\text{IMU}\to\text{Body}}$) `[BACKLOG]`:**
   - Automated straight-line off-diagonal cross-axis regression (see Section 8 above).
6. **Hardware-Level Pre-Capture Time Sync for CANedge2 `[BACKLOG]`:**
   - Hardware NTP / GPS-PPS discipline on CANedge2 to eliminate post-hoc clock offset/drift regression.
7. **Road-Scene Semantic Segmentation Auto-Labeler for DOGMa (`SegFormer` / `Mask2Former` on Cityscapes / Mapillary Vistas) `[BACKLOG]`:**
   - **Motivation:** `yolo26n.pt` (COCO) only detects discrete "thing" classes (`car`, `truck`, `bus`, `motorcycle`, `bicycle`, `person`) and cannot label continuous roadside structures (`building`, `wall`, `fence`, `vegetation`/`foliage`, `pole`, `road`, `sidewalk`).
   - **Architecture:** Run an offline GPU semantic segmentation pass in `tools/vision/` (inside `cv313`) to produce pixel-wise class masks (`road`, `sidewalk`, `building`, `wall`, `fence`, `pole`, `vegetation`, vehicles/VRUs). Project each occupied DOGMa grid cell $(c_x, c_y, z \approx 0.5\text{ m})$ into the camera image using calibrated `radar_camera_calib.json` extrinsics + `K` to auto-label thousands of frames for `calibrate_scene_priors.py` with zero manual point/box labeling.
8. **Automated DOGMa Inverse-Sensor Parameter Sweep (`log_odds` & Ray-Carving Optimizer) `[BACKLOG]`:**
   - **Motivation:** Current DOGMa inverse-sensor constants (`l_base = 1.45`, `l_slope = 0.14`, `clamp = [-3.0, +8.0]`, `ray_carve = -0.14`, `occ_mask >= 2.0`) were hand-engineered and validated empirically rather than mathematically optimized.
   - **Architecture:** Leverage the fast C++17 `radar_perception.dll` (`~0.245 ms/frame`, `~5 s` per 21k-frame drive) to run an automated grid/Bayesian sweep over `(l_base, l_slope, lo_min, lo_max, ray_carve)` scored jointly against Vision YOLO26 stationary recall, `11/11` scenario scorecard purity, and false-positive clutter rate.





