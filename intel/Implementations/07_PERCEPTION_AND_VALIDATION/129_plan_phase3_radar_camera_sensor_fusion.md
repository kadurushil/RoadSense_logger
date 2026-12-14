# Phase 3 Implementation Plan: On-Device Radar–Camera Sensor Fusion & FCW Clutter Gate

> **Plan ID:** `129` (Spec Reference: [122_spec_on_device_vision_ipm_sensor_fusion.md](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/122_spec_on_device_vision_ipm_sensor_fusion.md))  
> **Branch:** `Vision`  
> **Scope:** All core sensor fusion modules, temporal alignment, 2-domain track association, stray radar clutter suppression, `FusionFcwEvaluator`, and live Viewfinder / 2D & 3D BEV fused rendering + diagnostic `Raw` / `Diag` / `Clean` toggle.  
> **Explicitly Deferred (per user instruction):** Autonomous Dual-Zone Road AE (Item 3) and active-recording AI Vision / `vision_tracks.csv` logging (Item 4).  
> **Mirrored Workspace Copy:** [129_plan_phase3_radar_camera_sensor_fusion.md](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/129_plan_phase3_radar_camera_sensor_fusion.md)

---

## 1. Goal Description

RoadSense now runs two independent real-time perception pipelines in non-recording live mode:
1. **20 Hz TI AWR1843BOOST Hardware Radar Tracker (TLV 3):** High-precision longitudinal range ($y$) and radial/Cartesian Doppler velocity ($v_x, v_y$), but susceptible to **stationary roadside/indoor multipath clutter** (walls, guardrails, signposts, foliage) and lacking semantic object classes.
2. **10 Hz On-Device AI Vision (`YOLOv8n FP16 GPU v2` + `VisionIpmProjector` + `VisionTrackManager`):** High semantic accuracy (`car`, `motorcycle`, `truck`, `bus`, `bicycle`, `person`) and crisp 2D image localization, but monocular IPM range uncertainty grows quadratically with distance ($\sigma_y \propto y^2 / (f_y H)$).

**Phase 3 builds the on-device sensor fusion layer** that combines the best of both sensors at 20 Hz without interfering with `RadarProcessingWorker` or allocating per-frame heap garbage:
- **Exact Clock-Domain Alignment:** Stamps `hostCaptureMonoNs = SystemClock.elapsedRealtimeNanos()` in `VisionFrameTap` so Camera2 frames and USB Radar packets share the exact same `CLOCK_BOOTTIME` domain (preventing silent `|Δt| > 350 ms` skips on HALs where `Image.timestamp` uses `CLOCK_MONOTONIC`).
- **Two-Domain Association (`RadarVisionFusionEngine`):** Associates 20 Hz `RadarTrack`s with time-propagated `CONFIRMED`/`COASTING` `VisionTrackedObject`s using **both** ground-plane Mahalanobis distance ($d^2_{\text{ground}}$) and normalized camera-image reprojection overlap (with 15% padded box margin + continuity bonus).
- **4-State Track Classification & Hysteresis:** Classifies every scene object into `CONFIRMED_FUSED`, `RADAR_CLUTTER_SUPPRESSED`, `RADAR_ONLY_PASSIVE`, or `VISION_ONLY` with temporal hysteresis (`>= 2` matched frames to confirm fusion, `>= 8` unmatched in-FOV frames `~400 ms` to suppress stray clutter).
- **Multi-Sensor FCW Gate (`FusionFcwEvaluator`):** Boosts FCW confidence on `CONFIRMED_FUSED` in-corridor targets, suppresses hardware FCW false triggers caused by `RADAR_CLUTTER_SUPPRESSED` tracks, and falls back gracefully to baseline radar FCW outside camera FOV / beyond `35 m` / when Vision is OFF.
- **Unified Diagnostic & Clean Rendering:** Adds a 1-tap fusion mode toggle (`Fus:Raw` / `Fus:Diag` / `Fus:Clean`) across Viewfinder overlays (`VisionDetectionOverlay`, `ViewfinderRadarOverlay`) and 2D/3D BEV (`RadarGlBevRenderer`, `BevGlVertexPacker`, `RadarBevPlot`), plus live fusion counters in `VisionDashboardCard`.

---

## 2. User Review Required & Open Questions

> [!IMPORTANT]
> **1. Fusion Display Modes (`Fus:Raw` → `Fus:Diag` → `Fus:Clean`) & Default:**  
> Should the fusion toggle cycle through 3 modes:
> - **`Fus:Raw`**: Unfused baseline (Phase 2 behavior — raw radar + raw vision side-by-side).
> - **`Fus:Diag`** *(Recommended initial default when Vision is ON)*: Highlights `CONFIRMED_FUSED` tracks in bright emerald (`#00E676`) with semantic class (`CAR` / `BIKE` / `PERSON`), and renders `RADAR_CLUTTER_SUPPRESSED` tracks **dimmed translucent gray (`[CLUT]`)** so you can visually verify stray radar tracks being caught in real time.
> - **`Fus:Clean`**: Hides `RADAR_CLUTTER_SUPPRESSED` tracks completely for a clean, clutter-free cockpit.

> [!IMPORTANT]
> **2. Deduplicating Overlapping Vision Boxes in 2D/3D BEV:**  
> When a Vision track fuses with a Radar track (`CONFIRMED_FUSED`), should the 2D/3D BEV hide the separate magenta Vision IPM wireframe box for that matched `visionTrackId` and render **one unified `#00E676` Fused 3D box** (using Radar's exact `(x, y, vx, vy)` + Vision's class label like `#12 CAR`), while continuing to render unmatched `VISION_ONLY` objects as hollow magenta boxes? *(Recommended: Yes — prevents overlapping double boxes in BEV/3D while preserving unmatched vision visibility.)*

> [!IMPORTANT]
> **3. Handheld Extrinsics & Fail-Safe FCW Policy:**  
> - **(a) Handheld Mode Guard:** In `HANDHELD_DYNAMIC` mode, the phone moves independently of the radar mounting bracket, so calibrated Radar→Camera extrinsics no longer match. Should fusion automatically fall back to `RADAR_ONLY_PASSIVE` (showing `Fusion: Mounted Only` in the Vision card) whenever `HANDHELD_DYNAMIC` is active? *(Recommended: Yes — prevents false clutter suppression when panning the phone by hand.)*
> - **(b) Rapid-Closing Fail-Safe:** In `FusionFcwEvaluator`, should a hardware `FCW Stage 2` target with rapid closing speed (`vy < -3.0 m/s` and `TTC < 1.5 s`) never be suppressed by the vision clutter gate as an automotive fail-safe? *(Recommended: Yes — keeps safety conservative against momentary detector miss on dark/unusual obstacles.)*

---

## 3. Pipeline & Threading Architecture

```mermaid
flowchart LR
    subgraph CameraPath["Camera2 + AI Vision (~10 Hz, Live Non-Recording Only)"]
        FT["VisionFrameTap\n(stamps hostCaptureMonoNs)"] --> VC["VisionPipelineController\nYOLOv8n FP16 + IPM + VisionTrackManager"]
        VC --> VR["latestVisionResult\n(CONFIRMED / COASTING VisionTrackedObject[])"]
    end

    subgraph RadarPath["TI AWR1843 Radar (20 Hz)"]
        USB["RadarProcessingWorker\n(Untouched: USB -> Disk -> TLV Decode)"] --> DP["RadarDisplayPacer\n(VSync-paced 20 Hz emission)"]
    end

    subgraph FusionLayer["Phase 3 Sensor Fusion (< 0.15 ms, Zero-GC)"]
        DP --> RFE["RadarVisionFusionEngine\n1. Clock & Mounted-Mode Guard\n2. Vision Constant-Velocity Extrapolation\n3. 2-Domain Gate (Mahalanobis + Reproj)\n4. Greedy 1-to-1 + Tid Hysteresis"]
        VR --> RFE
        CAL["CalibrationParameters + CameraIntrinsics"] --> RFE
        RFE --> FFE["FusionFcwEvaluator\n(Boosted Fused FCW / Clutter Suppress / Fallback)"]
        FFE --> SNAP["latestFusedScene: StateFlow<FusedSceneSnapshot?>\n+ lock-free push to GL BEV"]
    end

    subgraph Renderers["Direct-Canvas & OpenGL ES 3.0 Consumers"]
        SNAP --> VDO["VisionDetectionOverlay\n(Fused Emerald Box + Radar Range/Vel)"]
        SNAP --> VRO["ViewfinderRadarOverlay\n(Class Tags + Clutter Dim/Hide + Fused FCW Banner)"]
        SNAP --> GLB["RadarGlBevRenderer / BevGlVertexPacker\n(Unified Fused 3D Box + Clutter Dim/Hide)"]
        SNAP --> SKB["RadarBevPlot (Skia 2D Fallback)"]
    end
```

### Key Architectural Guarantees
1. **Zero Interference with Data Logging:** `RadarProcessingWorker` (USB serial ingestion + `sessionRecorder.writeFrame`) is **never modified**. Fusion executes strictly on the paced display emission path (`RadarDisplayPacer` listener), and short-circuits immediately (`0.00 ms`) whenever AI Vision is OFF, soft-paused, in `REPLAY_MP4`, or locked during recording.
2. **Zero Per-Frame Heap Churn in Hot Loops:** `RadarVisionFusionEngine` pre-allocates fixed arrays (`MAX_RADAR_TRACKS = 64`, `MAX_VISION_TRACKS = 24`, `costMatrix = FloatArray(64 * 24)`, `historySlots = Array(64)`) and reuses a single `PrecomputedProjection` per frame.
3. **Exact Clock Synchronization:** Adding `hostCaptureMonoNs = SystemClock.elapsedRealtimeNanos()` in `VisionFrameTap` guarantees $\Delta t = (t_{\text{radar}} - t_{\text{vision}}) \times 10^{-9}$ is always in the identical `CLOCK_BOOTTIME` epoch as `RadarFrame.rawPacket.hostTimestampNs`, immune to `CLOCK_MONOTONIC` vs `CLOCK_BOOTTIME` drift after device sleep.

---

## 4. Mathematical Formulation & Gating Policy

### 4.1 Temporal Alignment & Staleness Gate
Given a paced `RadarFrame` at `t_r = radarFrame.rawPacket.hostTimestampNs` and the latest `VisionFrameResult` at `t_v = visionResult.hostCaptureMonoNs`:
$$\Delta t = (t_r - t_v) \times 10^{-9}\text{ s}$$
- If Vision is unavailable, in `REPLAY_MP4`, in `HANDHELD_DYNAMIC`, or $|\Delta t| > 0.35\text{ s}$: bypass association and classify all radar tracks as `RADAR_ONLY_PASSIVE`.
- Otherwise, clamp forward extrapolation to $\Delta t_{\text{eff}} = \text{clamp}(\Delta t, -0.05\text{ s}, 0.35\text{ s})$ and predict each `CONFIRMED`/`COASTING` vision track forward:
  $$x_v' = x_v + v_{x,v} \Delta t_{\text{eff}}, \qquad y_v' = \max(0.5,\; y_v + v_{y,v} \Delta t_{\text{eff}})$$
  $$\text{box}_v' = [\text{left} + v_{bx}\Delta t_{\text{eff}},\; \text{top} + v_{by}\Delta t_{\text{eff}},\; \text{right} + v_{bx}\Delta t_{\text{eff}},\; \text{bottom} + v_{by}\Delta t_{\text{eff}}]$$

### 4.2 Two-Domain Association Cost Matrix
For each pair `(RadarTrack r, VisionTrackedObject v)`:

1. **Domain 1 — Metric Ground Mahalanobis Gate:**
   - Radar lateral and longitudinal 1$\sigma$ uncertainties:
     $$\sigma_{x,r} = \max(0.45,\; 0.035 \cdot y_r), \qquad \sigma_{y,r} = \max(0.35,\; 0.015 \cdot y_r)$$
   - Vision uncertainties `v.sigmaXM`, `v.sigmaYM` (from `PrecomputedIpmTransform`, scaled slightly for extrapolation: $+\; 0.5|\Delta t_{\text{eff}}|$).
   - Squared Mahalanobis distance:
     $$d^2_{\text{ground}} = \frac{(x_r - x_v')^2}{\sigma_{x,r}^2 + \sigma_{x,v}^2} + \frac{(y_r - y_v')^2}{\sigma_{y,r}^2 + \sigma_{y,v}^2}$$
   - `groundPass`: `v.hasGroundProjection` and $d^2_{\text{ground}} \le 9.0$ ($3\sigma$) and $|x_r - x_v'| \le \max(2.2,\; 0.12 y_r)$ and $|y_r - y_v'| \le \max(5.0,\; 0.35 y_r)$.

2. **Domain 2 — Normalized Camera Reprojection Gate:**
   - Using `SpatialProjectionEngine.PrecomputedProjection` over a unit normalized viewport (`1000 × 1000` or direct normalized `[0..1]^2` helper), project both:
     - Ground base: $P_{\text{base}} = \Pi(x_r, y_r, -H_{\text{radar}})$
     - Vehicle body center: $P_{\text{body}} = \Pi(x_r, y_r, -H_{\text{radar}} + 0.80\text{ m})$
   - Compute padded vision box with `15%` relative margin (minimum `0.025` normalized):
     $$\text{pad}_u = \max(0.025,\; 0.15 \cdot w_v), \qquad \text{pad}_v = \max(0.025,\; 0.15 \cdot h_v)$$
   - `reprojPass`: `true` if $P_{\text{base}}$ or $P_{\text{body}}$ falls inside the padded box, with normalized center-offset distance $d_{\text{reproj}} \in [0, 1]$ (minimum of base-to-bottom-center and body-to-box-center normalized distances).

3. **Gate Combination & Hysteresis Continuity:**
   - **Primary Match (`groundPass && reprojPass`):**
     $$C(r, v) = 0.55 \cdot \frac{d^2_{\text{ground}}}{9.0} + 0.45 \cdot d_{\text{reproj}}$$
   - **Long-Range / Clipped Rescue (`reprojPass && (v.isBottomClipped || r.y > 28f || !v.hasGroundProjection)`):**
     Allows tight image overlap (`d_reproj <= 0.65`) to match even when bottom-edge clipping or $>28\text{ m}$ monocular IPM degrades longitudinal range accuracy, with penalty `+0.35` so dual-domain matches always win first.
   - **Continuity Bonus:** Subtract `0.10f` (clamped $\ge 0$) when `(r.tid, v.trackId)` matched in the previous frame to eliminate cross-swapping between closely spaced vehicles.
   - Solve **1-to-1 greedy minimum-cost bipartite assignment** over the pre-allocated `costMatrix`.

### 4.3 Reliable Camera FOV & Temporal Hysteresis State Machine
A radar track `(r.x, r.y)` is considered **inside reliable Vision FOV** when:
$$|\text{atan2}(x_r, y_r)| < \frac{\text{HFOV}_{\text{eff}}}{2} - 6^\circ \quad \land \quad 4.0\text{ m} \le y_r \le 35.0\text{ m}$$
where $\text{HFOV}_{\text{eff}} = 2 \cdot \arctan\left(\frac{W_{\text{vid}}}{2 f_x}\right)$ from live `CameraIntrinsics` (falling back to `params.hfovDeg`).

Per-`tid` hysteresis counters (stored in fixed 64-slot table):
- **On match with Vision track:**
  - `matchStreak = (matchStreak + 1).coerceAtMost(100)`
  - `unmatchedInFovStreak = 0`
  - `graceMissCount = 0`
  - `lastMatchedVisionId = v.trackId`
  - If `matchStreak >= 2`: **`CONFIRMED_FUSED`** (else stays `RADAR_ONLY_PASSIVE` on frame 1 until corroborated on frame 2).
- **On no match:**
  - If previously `CONFIRMED_FUSED` and `graceMissCount < 3` (`<= 150 ms` brief single-frame YOLO blink): hold **`CONFIRMED_FUSED`** (`graceMissCount++`) using last semantic label while still tracking Radar `(x, y, vx, vy)`.
  - Otherwise clear fused latch (`matchStreak = 0`).
  - If inside reliable Vision FOV: increment `unmatchedInFovStreak`. Once `unmatchedInFovStreak >= 8` (`~400 ms` at 20 Hz): **`RADAR_CLUTTER_SUPPRESSED`**.
  - Otherwise (outside FOV, `< 4 m`, `> 35 m`, or `< 8` frames unmatched): **`RADAR_ONLY_PASSIVE`**.

---

## 5. Proposed Changes

### Component 1: Fusion Models & Core Engine (`fusion/model/` & `fusion/engine/`)

#### [NEW] [FusionModels.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/fusion/model/FusionModels.kt)
Defines immutable Phase 3 fusion data models and UI display enum:
```kotlin
enum class FusionDisplayMode(val shortLabel: String, val fullLabel: String) {
    RAW_RADAR("Raw", "Raw Unfused"),
    FUSED_DIAGNOSTIC("Diag", "Fused + Clutter Diag"),
    FUSED_CLEAN("Clean", "Fused Clean");

    fun next(): FusionDisplayMode = entries[(ordinal + 1) % entries.size]
    val isFusionActive: Boolean get() = this != RAW_RADAR
}

enum class FusionTrackStatus {
    CONFIRMED_FUSED,
    RADAR_CLUTTER_SUPPRESSED,
    RADAR_ONLY_PASSIVE,
    VISION_ONLY
}

enum class FusedFcwLevel {
    NONE,
    VISION_PRE_ALERT,
    RADAR_ONLY_FALLBACK,
    SUPPRESSED_CLUTTER_ALERT,
    WARNING_FUSED,
    CRITICAL_FUSED
}

@Immutable
data class FusedTrack(
    val status: FusionTrackStatus,
    val radarTrackId: Int?,          // Non-null for Radar-backed statuses
    val radarTrackIndex: Int = -1,   // Index into RadarFrame.tracks for O(1) lookup
    val visionTrackId: Int?,         // Non-null for CONFIRMED_FUSED and VISION_ONLY
    val semanticLabel: String?,      // "car", "motorcycle", "truck", "bus", "person"
    val visionConfidence: Float = 0f,
    val xM: Float,                   // Radar x when available, else Vision IPM x
    val yM: Float,                   // Radar y when available, else Vision IPM y
    val vxMps: Float,                // Radar vx when available, else Vision vx
    val vyMps: Float,                // Radar vy when available, else Vision vy
    val rangeM: Float,
    val ttcSec: Float,
    val isStationary: Boolean = false,
    val isConfirmedOrCoasted: Boolean = true,
    val matchStreak: Int = 0,
    val unmatchedInFovStreak: Int = 0,
    val groundMahalSq: Float = Float.NaN,
    val reprojScore: Float = Float.NaN
)

@Immutable
data class FusedFcwDecision(
    val level: FusedFcwLevel = FusedFcwLevel.NONE,
    val targetTrackId: Int? = null,
    val targetLabel: String? = null,
    val rangeM: Float = Float.POSITIVE_INFINITY,
    val ttcSec: Float = Float.POSITIVE_INFINITY,
    val relativeVyMps: Float = 0f,
    val hardwareFcwStage: Int = 0,
    val reason: String = ""
)

@Immutable
data class FusedSceneSnapshot(
    val radarFrameNumber: Long,
    val radarTimestampNs: Long,
    val visionTimestampNs: Long,
    val timeDeltaMs: Float,
    val isVisionLinked: Boolean,
    val inactiveReason: String? = null, // e.g. "Vision OFF", "Handheld Mode", "Stale >350ms"
    val fusedTracks: List<FusedTrack>,
    val radarStatusByTid: Map<Int, FusedTrack>,    // O(1) lookup for BEV & ViewfinderRadarOverlay
    val visionStatusById: Map<Int, FusedTrack>,    // O(1) lookup for VisionDetectionOverlay & BEV dedup
    val fcwDecision: FusedFcwDecision,
    val confirmedFusedCount: Int,
    val clutterSuppressedCount: Int,
    val radarOnlyCount: Int,
    val visionOnlyCount: Int,
    val fusionComputeMs: Float
)
```

#### [NEW] [RadarVisionFusionEngine.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/fusion/engine/RadarVisionFusionEngine.kt)
- Pure Kotlin, zero-GC stateful fusion engine (unit-testable on JVM without Android framework):
  - Pre-allocated `FloatArray(MAX_RADAR * MAX_VISION)` cost matrix, `BooleanArray` match masks, 64-slot `TidHistorySlot` table.
  - `fuse(radarFrame, visionResult, calibrationParams, intrinsics, isVisionLiveActive, extrinsicsMode, confirmedTracksOnly)` returning `FusedSceneSnapshot`.
  - Uses `SpatialProjectionEngine.PrecomputedProjection` with normalized `[0..1]^2` output for reprojection gating, matching `VisionDetectionOverlay`'s exact coordinate frame.
  - `reset()` clears all `TidHistorySlot` hysteresis states cleanly on Vision toggle OFF, Radar disconnect, or lens/mode switch.

#### [NEW] [FusionFcwEvaluator.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/fusion/engine/FusionFcwEvaluator.kt)
- Pure Kotlin evaluator computing `FusedFcwDecision` from `FusedTrack` list + hardware `RadarCanOutputs?.fcw`:
  - Checks in-corridor (`|xM| <= 1.8f`, `yM in 1.5f..60f`, `vyMps < -0.5f`) TTC and hardware FCW target correspondence.
  - Enforces safety policy: `CONFIRMED_FUSED` upgrades/confirms FCW (`WARNING_FUSED` / `CRITICAL_FUSED`), `RADAR_CLUTTER_SUPPRESSED` suppresses non-fail-safe hardware FCW alerts (`SUPPRESSED_CLUTTER_ALERT`), `RADAR_ONLY_PASSIVE` preserves baseline `RADAR_ONLY_FALLBACK`, and `VISION_ONLY` can emit soft `VISION_PRE_ALERT` (`TTC < 2.5 s`, `y < 20 m`).

---

### Component 2: Clock-Domain Synchronization (`vision/`)

#### [MODIFY] [VisionFrameTap.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/vision/VisionFrameTap.kt)
- Add `var hostCaptureMonoNs: Long = 0L` to `YuvScratchFrame`.
- Capture `val hostMonoNs = SystemClock.elapsedRealtimeNanos()` in `onImageAvailableListener` right when `image` is acquired and store it on `scratchBuffer.hostCaptureMonoNs`.

#### [MODIFY] [VisionModels.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/vision/VisionModels.kt)
- Add `val hostCaptureMonoNs: Long = frameTimestampNs` to `VisionFrameResult` (default preserves backward compatibility for all existing unit tests).

#### [MODIFY] [VisionPipelineController.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/vision/VisionPipelineController.kt)
- Propagate `hostCaptureMonoNs = scratch.hostCaptureMonoNs` when constructing `VisionFrameResult` (and `SystemClock.elapsedRealtimeNanos()` in replay mode, where fusion is explicitly gated off anyway).

---

### Component 3: Settings, Persistence & ViewModel Integration (`DebugToggles`, `AppPreferences`, `RadarViewModel`)

#### [MODIFY] [DebugToggles.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/DebugToggles.kt)
- Add `fusionDisplayMode: FusionDisplayMode = FusionDisplayMode.FUSED_DIAGNOSTIC` to `DebugToggleSnapshot` and `DebugToggles` (`setFusionDisplayMode`, `cycleFusionDisplayMode`).

#### [MODIFY] [AppPreferences.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/storage/AppPreferences.kt)
- Persist `KEY_FUSION_DISPLAY_MODE` (`var fusionDisplayMode: FusionDisplayMode`, default `FUSED_DIAGNOSTIC`).

#### [MODIFY] [RadarViewModel.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/RadarViewModel.kt)
- Instantiate `private val radarVisionFusionEngine = RadarVisionFusionEngine()`.
- Expose `val latestFusedScene: StateFlow<FusedSceneSnapshot?>` and a zero-allocation `addFusedSceneListener` / `removeFusedSceneListener` (or read via `AtomicReference`) for `RadarGlBevRenderer`.
- Register a lightweight listener on `displayPacer.addFrameListener { frame -> ... }`:
  - Only runs `radarVisionFusionEngine.fuse(...)` when Vision is enabled, live (`LIVE_CAMERA`), not recording-locked, and `frame != null`.
  - When Vision is disabled / recording starts / Radar disconnects, resets `radarVisionFusionEngine.reset()` and emits `null` so overhead is strictly `0.00 ms`.
- Add `setFusionDisplayMode(mode)` and `cycleFusionDisplayMode()`.

---

### Component 4: Viewfinder Overlays & Fused FCW HUD (`ui/components/` & `ui/screens/`)

#### [MODIFY] [VisionDetectionOverlay.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/VisionDetectionOverlay.kt)
- Pass `fusedSceneState: State<FusedSceneSnapshot?>` and `fusionDisplayMode: FusionDisplayMode` into `VisionDetectionOverlay` / `IsolatedVisionDetectionOverlay`.
- When `fusionDisplayMode.isFusionActive`:
  - Look up `fused = fusedScene?.visionStatusById?.get(trk.trackId)`:
    - If `fused?.status == CONFIRMED_FUSED`: draw emerald `#00E676` border (or red if `CRITICAL_FUSED` / `WARNING_FUSED`), and format badge using Radar's accurate range & speed: `#R${fused.radarTrackId} ${trk.label.uppercase()} ${fused.rangeM}m [FUS]`.
    - Otherwise (`VISION_ONLY`): keep class color + `~` approximate IPM distance.
  - Enhance Vision HUD pill when fusion is linked: `AI: 9.8 FPS | 2 FUS | 3 CLUT` (or `AI: 9.8 FPS | HH 1.35m` in Handheld mode).

#### [MODIFY] [ViewfinderRadarOverlay.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/ViewfinderRadarOverlay.kt) & [SpatialProjectionEngine.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/fusion/engine/SpatialProjectionEngine.kt)
- Add optional `fusionStatus: FusionTrackStatus? = null` and `semanticLabel: String? = null` fields to `ProjectedRadarLollipop`.
- Pass `fusedSceneProducer: (() -> FusedSceneSnapshot?)? = null` into `ViewfinderRadarOverlay` (preserving existing call sites with default `null`).
- Behavior by `DebugToggles.fusionDisplayMode`:
  - `RAW_RADAR`: Identical to today.
  - `FUSED_CLEAN`: Skips rendering `RADAR_CLUTTER_SUPPRESSED` lollipops; labels `CONFIRMED_FUSED` as `ID:12 [CAR] • 14m` with emerald-green accent ring.
  - `FUSED_DIAGNOSTIC`: Renders `RADAR_CLUTTER_SUPPRESSED` lollipops dimmed translucent gray (`0x669E9E9E`) labeled `ID:7 [CLUT] • 9m`, and `CONFIRMED_FUSED` in emerald-green with class tag.
- Draw a crisp top-center Fused FCW Banner when `fcwDecision.level` is `CRITICAL_FUSED`, `WARNING_FUSED`, or (in `FUSED_DIAGNOSTIC`) `SUPPRESSED_CLUTTER_ALERT` (`"FCW SUPPRESSED • NO VISUAL MATCH"`).

---

### Component 5: 2D & 3D OpenGL BEV + Skia Fallback + UI Controls

#### [MODIFY] [RadarGlBevRenderer.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/gl/RadarGlBevRenderer.kt) & [RadarGlBevView.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/gl/RadarGlBevView.kt)
- Add `fusionDisplayMode: FusionDisplayMode = FusionDisplayMode.FUSED_DIAGNOSTIC` to `BevRenderConfig`.
- Add lock-free `latestFusedSceneRef = AtomicReference<FusedSceneSnapshot?>(null)` and `updateFusedScene(snapshot)` on `RadarGlBevRenderer`, fed directly from `RadarViewModel` in `RadarGlBevView`.

#### [MODIFY] [BevGlVertexPacker.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/gl/BevGlVertexPacker.kt) & [BevGlShaders.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/gl/BevGlShaders.kt)
- Pass `fusedScene: FusedSceneSnapshot?` and `fusionDisplayMode: FusionDisplayMode` into `pack2D(...)` and `pack3D(...)`:
  - In `FUSED_CLEAN`: skip `RADAR_CLUTTER_SUPPRESSED` radar tracks; render `CONFIRMED_FUSED` radar tracks in vivid fused emerald (`#00E676`) with semantic tag `#12 CAR`; skip duplicate magenta Vision wireframe boxes for any `visionTrackId` already fused (`fusedScene.visionStatusById[trk.trackId]?.status == CONFIRMED_FUSED`).
  - In `FUSED_DIAGNOSTIC`: render `RADAR_CLUTTER_SUPPRESSED` radar tracks in faint dimmed gray (`alpha = 0.25f`, label `#7 [CLUT]`) while still deduplicating fused Vision boxes and coloring `CONFIRMED_FUSED` emerald.
  - Add 2D ring shader style sentinel `STYLE_TRACK_FUSED = -3f` (emerald `#00E676`) and `STYLE_TRACK_CLUTTER = -4f` (dimmed gray `#78909C`) in `BevGlShaders.kt`.
  - Respect `fusedScene.fcwDecision` for the 3D/2D FCW top banner (`SUPPRESSED_CLUTTER_ALERT` suppresses the alarming red banner in `FUSED_CLEAN`).

#### [MODIFY] [RadarBevPlot.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/RadarBevPlot.kt), [FullscreenSbsPreview.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/FullscreenSbsPreview.kt), [FullscreenRadarBevPreview.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/FullscreenRadarBevPreview.kt), [VisionDashboardCard.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/screens/VisionDashboardCard.kt)
- Mirror fused coloring/filtering in Skia 2D `RadarBevPlot` fallback.
- Add compact single-line `Fus:Raw` / `Fus:Diag` / `Fus:Clean` chip (strictly `maxLines = 1`, `softWrap = false`) to `RadarBevPlot`, `FullscreenSbsPreview`, and `FullscreenRadarBevPreview`.
- Add a compact **Sensor Fusion Status Card** in `VisionDashboardCard.kt` showing live `FusionDisplayMode` selector + real-time fused/suppressed/vision-only counts & `Δt` sync latency (isolated in its own leaf composable so `VisionDashboardCard` stays recomposition-free).

---

## 6. Verification Plan

### Automated JVM Unit Tests
#### [NEW] [RadarVisionFusionEngineTest.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/fusion/RadarVisionFusionEngineTest.kt)
1. **Dual-Domain Association & 2-Frame Confirmation Hysteresis:** Synthetic car at `(0.5 m, 14.0 m)` matching both ground Mahalanobis and camera reprojection stays `RADAR_ONLY_PASSIVE` on frame 1 and promotes to `CONFIRMED_FUSED` on frame 2, preserving Radar `(x, y, vx, vy)` with Vision class `"car"`.
2. **Brief Vision Blink Latch (`<= 3` frames):** Dropping vision detection for 2 radar frames (`100 ms`) keeps `CONFIRMED_FUSED` latched; dropping for 4+ frames releases the latch cleanly.
3. **Stray Clutter Suppression (`>= 8` frames in FOV):** Static guardrail/wall radar track at `(0.0 m, 12.0 m)` inside camera FOV with zero vision boxes transitions to `RADAR_CLUTTER_SUPPRESSED` strictly on frame 8 (`~400 ms`), while a track at `(25.0 m, 10.0 m)` outside HFOV or at `45.0 m` (> 35 m) stays `RADAR_ONLY_PASSIVE` forever.
4. **Temporal Extrapolation & Staleness Cutoff:** Vision track moving at `vy = -5 m/s` captured `100 ms` earlier extrapolates `0.5 m` closer and associates accurately; vision snapshot older than `350 ms` falls back cleanly to `RADAR_ONLY_PASSIVE`.
5. **1-to-1 Multi-Vehicle Continuity:** Two adjacent vehicles separated laterally by `3.0 m` associate 1-to-1 without swapping `tid <-> visionTrackId`.
6. **Handheld Mode & Replay Mode Guard:** Verifies fusion gracefully returns `isVisionLinked = false` (`RADAR_ONLY_PASSIVE`) when `HANDHELD_DYNAMIC` or Vision OFF.

#### [NEW] [FusionFcwEvaluatorTest.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/fusion/FusionFcwEvaluatorTest.kt)
1. `CONFIRMED_FUSED` in-corridor closing target (`TTC = 1.4 s`) emits `CRITICAL_FUSED`.
2. Hardware FCW firing on a `RADAR_CLUTTER_SUPPRESSED` stationary target emits `SUPPRESSED_CLUTTER_ALERT`.
3. Fail-safe rapid closing Stage 2 target (`vy = -5.0 m/s`, `TTC = 1.1 s`) is never suppressed.
4. Hardware FCW on a `RADAR_ONLY_PASSIVE` target (`42 m` or Vision OFF) preserves `RADAR_ONLY_FALLBACK`.

#### [MODIFY] [BevGlVertexPackerTest.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/ui/components/gl/BevGlVertexPackerTest.kt)
- Verify `FUSED_CLEAN` hides `RADAR_CLUTTER_SUPPRESSED` boxes and deduplicates matched Vision boxes in both 2D and 3D packing.
- Verify `FUSED_DIAGNOSTIC` emits dimmed gray clutter geometry while coloring `CONFIRMED_FUSED` tracks emerald.

#### Exact Verification Commands
```powershell
$env:JAVA_HOME = "C:\Users\rakadu1.AHEAD\Android_Studio\android-studio-quail4-windows\android-studio\jbr"
./gradlew testDebugUnitTest --tests "com.bajajauto.roadsense.fusion.RadarVisionFusionEngineTest" --tests "com.bajajauto.roadsense.fusion.FusionFcwEvaluatorTest" --tests "com.bajajauto.roadsense.ui.components.gl.BevGlVertexPackerTest"
./gradlew testDebugUnitTest assembleDebug
```

### Manual Verification (On-Device Bench & Road Test)
1. **Indoor Bench Stray-Track Rejection Test:** Connect AWR1843 radar in `Mounted` mode pointing at an empty wall/corridor with AI Vision ON and `Fus:Diag` active. Confirm static indoor radar ghost tracks inside the camera FOV turn **dimmed gray (`[CLUT]`)** after `~400 ms` (~8 frames), then toggle `Fus:Clean` and confirm they disappear cleanly.
2. **Live Person / Vehicle Fusion Test:** Step into the radar + camera FOV (or point at live vehicles). Confirm the radar track + YOLO box fuse within `~100 ms` (2 frames) into a single **emerald `#00E676`** box labeled with class + Radar range/speed (`#R12 PERSON 6.4m`) on both Viewfinder and 3D BEV with zero duplicate Vision wireframe box.
3. **A/B Toggle & Zero-Interference Check:** Cycle `Fus:Raw` ↔ `Fus:Diag` ↔ `Fus:Clean` in Fullscreen SBS and verify `~10 Hz` Vision FPS and `20 Hz` Radar pacing stay smooth with zero jank; start recording and confirm AI Vision + Fusion immediately lock OFF cleanly.
