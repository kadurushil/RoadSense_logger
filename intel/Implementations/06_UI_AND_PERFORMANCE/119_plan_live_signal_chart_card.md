# Live 20 Hz Signal Chart (`CHART` Card) — Implementation Plan

## Goal Description

Add a dedicated **`CHART`** cockpit tab (`ChartDashboardCard`) providing a real-time, **Vector vSignalyzer-inspired 20 Hz multi-signal oscilloscope** for ADAS DSP, tracking, and vehicle control development. Engineers can visualize live and recently recorded radar (`TLV 1–6`), ego CAN, phone IMU, and GNSS signals with stacked or overlaid traces, legends, physical axes, pinch-to-zoom, pause/scrub inspection, and a collapsible signal-picker sidebar — **with strictly zero impact on 3.125 Mbps UART radar logging or video recording stability**.

---

## User Review Required

> [!IMPORTANT]
> **Portrait Tab Bar Upgrade (`MainActivity.kt`):** Adding an 8th tab (`Chart`) to `CockpitTab` would squeeze fixed-width tabs in Portrait mode on compact ~360dp phones. The plan upgrades the Portrait `PrimaryTabRow` to `PrimaryScrollableTabRow` (Landscape already uses a horizontal-scroll tab strip) to comply with the single-line/no-reflow rule.

> [!NOTE]
> **Always-On Background 2-Minute Ring Buffer:** `SignalChartEngine` will continuously capture a compact 2-minute (`2,400` samples @ 20 Hz) primitive `FloatArray` ring buffer (~320 KB total RAM, ~3 µs/frame off the UART thread) even while you are on the `SBS` or `Radar` tab. That way, if an interesting FCW trigger, cut-in, or tracking drop occurs while viewing `SBS`, switching to `CHART` and tapping **PAUSE** immediately reveals the preceding 2 minutes of signals.

## Open Questions

1. **Default Layout Mode:** Should the chart open in **`UNIT` (Grouped by Physical Unit — e.g., CAN Speed + EKF Speed + GNSS Speed overlaid in one `km/h` lane, Lead Range in a separate `m` lane)** or **`STACK` (1 dedicated lane per signal)** by default? *(All three modes — `STACK`, `UNIT`, and `OVER` — will be 1-tap switchable in the toolbar.)*
2. **Fullscreen Mode for `CHART`:** In Landscape with the signal sidebar collapsed, the chart already fills the dashboard below the 36dp tab bar. Would you also like a dedicated **Fullscreen `CHART`** button (hiding `LiveMetricsBar` and the tab bar, just like `Radar` and `SBS`), or is the collapsible sidebar inside the tab sufficient for v1?
3. **Additional Custom / Derived Signals:** Are there any specific derived signals beyond the 30-signal catalog below (such as `Speed Error = CAN - EKF`, `Yaw Rate Error = CAN - Phone Gyro Z`, or `Longitudinal Gap Time = Range / EgoSpeed`) that you'd like included out of the box?

---

## Architecture Overview

```mermaid
flowchart LR
    subgraph Producers ["Existing Sensor Streams (Zero UART Thread Blocking)"]
        DP["RadarDisplayPacer.latestFrame (20 Hz)"]
        IMU["ImuManager.telemetryState (25 Hz)"]
        GNSS["GnssLocationManager.latestFix (1-5 Hz)"]
    end

    subgraph Engine ["SignalChartEngine (ViewModel-Scoped, Dispatchers.Default)"]
        EX["SignalExtractor (30 Signals + Derived)"]
        RB["Primitive Ring Buffer\n30 x FloatArray(2400) + DoubleArray(2400)\n~320 KB static, 0 B/frame GC"]
        SNAP["Immutable Pause Snapshot\n(Frozen on PAUSE/Scrub)"]
    end

    subgraph UI ["ChartDashboardCard (Single-Tab Host)"]
        SB["Collapsible Signal Sidebar\nPresets + Category Accordions + Live Values"]
        TB["Compact Toolbar\nSTACK/UNIT/OVER • 5s..120s • AUTO/FIX • PAUSE • FIT"]
        CV["Single Direct-Canvas Renderer\n.graphicsLayer() • clearAndSetSemantics\nPre-allocated Path/Paint • Min-Max Decimation"]
    end

    DP --> EX
    IMU --> EX
    GNSS --> EX
    EX --> RB
    RB -->|"20 Hz DrawScope tick"| CV
    RB -->|"4 Hz numeric readout"| SB
    RB -.->|"Copy on PAUSE"| SNAP
    SNAP --> CV
    SB -->|"Selected Signal IDs\n(AppPreferences)"| CV
    TB -->|"Layout / Zoom / Cursor"| CV
```

### Core Performance Guarantees ("Log Without Lag")
- **Zero UART / Worker Thread Impact:** `SignalChartEngine` observes `displayPacer.latestFrame` (with a lightweight 20 Hz fallback ticker when radar is disconnected so IMU/GNSS still plot smoothly) on `Dispatchers.Default`, never touching `RadarSerialService` or `RadarProcessingWorker`.
- **Zero-Allocation Hot Path:** Pre-allocated `FloatArray(2400)` per signal channel + `DoubleArray(2400)` monotonic timestamps. Samples use `Float.NaN` for unavailable/stale signals (rendered as clean gaps, never misleading `0.0` drops).
- **Zero 20 Hz Compose Recomposition:** The chart plot reads an integer version counter strictly inside `Canvas { ... }` (`DrawScope`), wrapped in `.graphicsLayer()` + `.clearAndSetSemantics {}` (matching `LiveMetricsCanvasHud` and `LandscapeStatusPillCanvas`).
- **Peak-Preserving Min-Max Decimation:** When the visible sample count exceeds pixel width (e.g., `120 s` = `2,400` points in `800 px`), each pixel column plots `[min, max]` vertices so 1-frame spikes (such as an FCW pulse or DSP latency jump) are never aliased away, while keeping Skia vertex counts under ~1,600 per trace.

---

## Signal Catalog & Workspace Presets

| Category | Signal ID | Display Name | Unit | Source Field | Default Y Range | Trace Style |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **ADAS / Lead (TLV 6)** | `ACC_RANGE_Y` | ACC Lead Range (Y) | `m` | `canOutputs.acc.targetY` | `0 .. 120` | Continuous |
| | `ACC_LAT_X` | ACC Lead Lat (X) | `m` | `canOutputs.acc.targetX` | `-12 .. 12` | Continuous |
| | `ACC_REL_VY` | ACC Lead RelVel (Vy) | `m/s` | `canOutputs.acc.targetVy` | `-25 .. 25` | Continuous |
| | `ACC_TTI` | ACC TTI | `s` | `canOutputs.acc.ttiSec` (clamped `0..10`) | `0 .. 10` | Continuous |
| | `ACC_VSAFE` | ACC Safe Speed | `km/h` | `canOutputs.acc.vSafeMps * 3.6` | `0 .. 120` | Continuous |
| | `ADAS_FSM` | ADAS FSM State | `state` | `canOutputs.acc.adasFsmState` (`0..3`) | `0 .. 3` | **Step** |
| | `FCW_STAGE` | FCW Alert Stage | `stage` | `canOutputs.fcw.stage` (`0..2`) | `0 .. 2` | **Step** |
| | `FCW_TTC` | FCW TTC | `s` | `canOutputs.fcw.ttcSec` (clamped `0..10`) | `0 .. 10` | Continuous |
| | `BSD_LEVEL` | BSD Warning Level | `lvl` | `canOutputs.bsd.warningLevel` (`0..2`) | `0 .. 2` | **Step** |
| | `INPATH_Y` | Closest In-Path Y | `m` | Closest track (`\|x\| <= 2.2m, y > 0.5m`) | `0 .. 120` | Continuous |
| | `INPATH_VY` | Closest In-Path Vy | `m/s` | Closest in-path track `vy` | `-25 .. 25` | Continuous |
| **Ego CAN (TLV 5)** | `CAN_SPEED` | CAN Ego Speed | `km/h` | `canInputs.speedKmph` | `0 .. 120` | Continuous |
| | `CAN_YAWRATE` | CAN Yaw Rate | `deg/s` | `toDegrees(canInputs.yawRateRadps)` | `-60 .. 60` | Continuous |
| | `CAN_AX` | CAN Long. Accel | `m/s²` | `canInputs.accelXMps2` | `-8 .. 8` | Continuous |
| | `CAN_AY` | CAN Lat. Accel | `m/s²` | `canInputs.accelYMps2` | `-8 .. 8` | Continuous |
| | `CAN_TORQUE` | Motor Torque | `Nm` | `canInputs.motorTorqueNm` | `-40 .. 120` | Continuous |
| | `CAN_GRADE` | Road Grade | `deg` | `canInputs.roadGradeDeg` | `-15 .. 15` | Continuous |
| | `CAN_BRAKE` | Brake Status | `0/1` | `canInputs.brakeStatus` | `0 .. 1` | **Step** |
| **Tracker & DSP (TLV 4)** | `EKF_SPEED` | EKF Ego Speed | `km/h` | `diagnostics.egoEkfVy * 3.6` | `0 .. 120` | Continuous |
| | `EKF_YAWRATE` | EKF Yaw Rate | `deg/s` | `toDegrees(diagnostics.egoEkfYawRate)` | `-60 .. 60` | Continuous |
| | `EKF_AY` | EKF Long. Accel | `m/s²` | `diagnostics.egoEkfAy` | `-8 .. 8` | Continuous |
| | `IIR_SPEED` | IIR Ego Speed | `km/h` | `diagnostics.filteredVyIir * 3.6` | `0 .. 120` | Continuous |
| | `DSP_TIME_MS` | Tracker DSP Time | `ms` | `diagnostics.trackerProcTimeUs / 1000f` | `0 .. 50` | Continuous |
| | `RANSAC_INLIERS` | RANSAC Inliers | `cnt` | `diagnostics.numInliers` | `0 .. 150` | Continuous |
| | `POINTS_CNT` | Raw Points Count | `cnt` | `frame.points.size` | `0 .. 250` | Continuous |
| | `TRACKS_CNT` | Active Tracks | `cnt` | `frame.tracks.size` | `0 .. 32` | Continuous |
| | `MOTION_STATE` | Motion State | `state` | `diagnostics.motionState` (`-2..2`) | `-2 .. 2` | **Step** |
| **Phone IMU** | `IMU_GYRO_Z` | Phone Gyro Z (Yaw) | `deg/s` | `imuTelemetry.gyroRates[2]` | `-60 .. 60` | Continuous |
| | `IMU_LIN_AX` | Phone LinAccel X | `m/s²` | `imuTelemetry.linearAccel[0]` | `-8 .. 8` | Continuous |
| | `IMU_LIN_AY` | Phone LinAccel Y | `m/s²` | `imuTelemetry.linearAccel[1]` | `-8 .. 8` | Continuous |
| | `IMU_PITCH` | Phone Pitch | `deg` | `imuTelemetry.pitchDeg` | `-30 .. 30` | Continuous |
| | `IMU_ROLL` | Phone Roll | `deg` | `imuTelemetry.rollDeg` | `-30 .. 30` | Continuous |
| **GNSS** | `GNSS_SPEED` | GNSS Speed | `km/h` | `gnssFix.speedKmh` | `0 .. 120` | Continuous |
| | `GNSS_ACC` | GNSS Accuracy | `m` | `gnssFix.accuracyMeters` | `0 .. 30` | Continuous |

### Built-In 1-Tap Presets (Sidebar Header)
- **`ACC`:** `CAN Ego Speed`, `ACC Lead Range (Y)`, `ACC Lead RelVel (Vy)`, `ACC TTI`
- **`FCW`:** `Closest In-Path Y`, `Closest In-Path Vy`, `FCW TTC`, `FCW Stage`
- **`Sync`:** `CAN Ego Speed`, `EKF Ego Speed`, `GNSS Speed`, `CAN Yaw Rate`, `Phone Gyro Z (Yaw)`
- **`DSP`:** `Tracker DSP Time`, `RANSAC Inliers`, `Raw Points Count`, `Active Tracks`

---

## UI / UX Layout Design (vSignalyzer Mobile Ergonomics)

```text
┌───────────────────┬──────────────────────────────────────────────────────────────────────┐
│ SIGNALS      [✕]  │ [☰ 4] [STACK|UNIT|OVER] [5s|10s|30s|60s] [AUTO|FIX] [⏸ PAUSE] [FIT] │
├───────────────────┼──────────────────────────────────────────────────────────────────────┤
│ Presets:          │ ┌─ 120 ── ● CAN Ego Speed: 48.2 km/h  ● EKF Ego Speed: 47.9 km/h ──┐ │
│ [ACC][FCW][Sync]  │ │   60 ── ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ │ │
│ [DSP]    [Clear]  │ │    0 ── _______________________________________________________  │ │
├───────────────────┤ ├──────────────────────────────────────────────────────────────────┤ │
│ ▼ ADAS / Lead (2) │ │  100 ── ● ACC Lead Range (Y): 34.6 m  (min 18.2 / max 64.0)      │ │
│  [✓]● ACC Range Y │ │   50 ── ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ │ │
│      34.6 m       │ │    0 ── _______________________________________________________  │ │
│  [✓]● ACC RelVel  │ ├──────────────────────────────────────────────────────────────────┤ │
│      -2.4 m/s     │ │  +10 ── ● ACC Lead RelVel (Vy): -2.4 m/s                         │ │
│  [ ]● FCW Stage   │ │    0 ── ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ │ │
│ ▼ Ego CAN (1)     │ │  -10 ── _______________________________________________________  │ │
│  [✓]● CAN Speed   │ └────────┬──────────┬──────────┬──────────┬──────────┬─────────────┘ │
│      48.2 km/h    │       -30s       -24s       -18s       -12s        -6s        0.0s   │
│ ▶ Tracker DSP (1) │                                                                      │
│ ▶ Phone IMU (0)   │   Gestures: Pinch X/Y = Zoom • Drag = Pan/Pause • Tap = Cursor       │
└───────────────────┴──────────────────────────────────────────────────────────────────────┘
```

- **Landscape (Primary Cockpit View):** Side-by-side split with an animated collapsible left sidebar (`196 dp`) + full-height plot area on the right. Collapsing the sidebar (`[☰]`) gives 100% width to the waveforms.
- **Portrait:** The sidebar slides over the left edge as a dismissible overlay panel (`220 dp` with scrim) so the waveform plot never gets crushed to narrow strips on a 360dp portrait screen.
- **Legend & Axis Clarity:**
  - Every lane has a **44 dp left Y-axis gutter** with nice-number tick marks (e.g. `0, 25, 50, 75, 100`), unit label, and a zero reference line (`0.0`) highlighted whenever the lane spans negative and positive values.
  - Every lane has a **compact inline legend header** (color dot + signal name + current or cursor value + `min`/`max` in the visible window).
  - In **`OVER` (Overlay)** mode, a clean multi-item legend bar renders directly above the single plot, and Y-axis supports **Normalized `[0..100%]`** (when mixed units are overlaid) or **Physical Units** (when all overlaid signals share the same unit).
- **Interactive vSignalyzer Gestures:**
  - **Pinch horizontally:** Zooms visible time span smoothly between `2 s` and `120 s`.
  - **Pinch vertically:** Adjusts Y-axis span (automatically switches from `AUTO` to `MANUAL` until `AUTO` or `FIT` is tapped).
  - **1-finger horizontal drag:** Pans backward/forward through the 2-minute buffer (automatically pauses live scroll while inspecting history; tapping `LIVE` or `FIT` snaps right back to real-time).
  - **Tap anywhere on chart:** Places/moves a synchronized **vertical measurement crosshair** across all lanes simultaneously, displaying exact timestamp (`t = -6.45 s`) and every signal's exact sampled value at that timestamp. Double-tap clears the cursor and resets zoom.

---

## Proposed Changes

### 1. Chart Data Model & Lock-Free Ring Buffer (`chart/` package)

#### [NEW] [ChartSignal.kt](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/chart/ChartSignal.kt)
- Define `ChartSignalCategory` (`ADAS_LEAD`, `EGO_CAN`, `TRACKER_DSP`, `PHONE_IMU`, `GNSS`), `ChartLayoutMode` (`STACKED`, `GROUPED_BY_UNIT`, `OVERLAY`), `ChartYScaleMode` (`AUTO`, `FIXED`, `MANUAL`), `ChartPreset`, and `ChartSignal` enum (~32 signals with `id`, `shortName`, `unit`, `colorArgb`, `defaultMin`, `defaultMax`, `isStepSignal`, `decimalPlaces`).
- Pure extraction function `extractSignalsInto(outValues: FloatArray, frame: RadarFrame?, imu: ImuTelemetryState?, gnss: GnssFix?)` writing into a caller-owned `FloatArray` (zero heap allocation, `Float.NaN` for missing/invalid fields, `ttc`/`tti` sanity-clamped to `0..15s` so `Float.POSITIVE_INFINITY` never blows up auto-scaling).

#### [NEW] [SignalChartRingBuffer.kt](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/chart/SignalChartRingBuffer.kt)
- Pre-allocated circular buffer (`capacity = 2400` samples = 120 s @ 20 Hz):
  - `timestampsSec: DoubleArray(capacity)` (monotonic elapsed seconds)
  - `channels: Array<FloatArray>` (`ChartSignal.entries.size` × `FloatArray(capacity)`)
- Thread-safe `append(timestampSec: Double, values: FloatArray)` (O(1), 0 allocations).
- `copyWindowSnapshot(...)` / `freezeSnapshot(): SignalChartSnapshot` for pause/scrub inspection and deterministic unit testing.
- `computeNiceAxisTicks(minVal: Float, maxVal: Float, targetTickCount: Int): FloatArray` & `computeAutoBounds(...)` with 10% visual headroom and minimum span floor (prevents flat-line jitter on constant signals like `0.0`).
- `decimateMinMax(...)` helper mapping a visible time window `[tStart, tEnd]` onto pixel columns without dropping sharp spikes.

---

### 2. Persistence & ViewModel Integration

#### [MODIFY] [AppPreferences.kt](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/storage/AppPreferences.kt)
- Persist user chart preferences across app restarts:
  - `chartSelectedSignals: List<String>` (comma-separated signal names, default = `ACC` preset)
  - `chartLayoutMode: ChartLayoutMode`
  - `chartTimeWindowSec: Float` (default `15f`)
  - `chartYScaleMode: ChartYScaleMode` (default `AUTO`)

#### [MODIFY] [RadarViewModel.kt](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/RadarViewModel.kt)
- Instantiate `val signalChartBuffer = SignalChartRingBuffer(capacity = 2400)`.
- Expose `val chartSampleTick: StateFlow<Long>` (incremented at 20 Hz on new samples; observed ONLY inside `ChartCanvas` `DrawScope` when `CHART` tab is active).
- Expose `val chartLatestValues: StateFlow<FloatArray>` (throttled to ~4 Hz for sidebar live numeric values so sidebar Compose rows never recompose at 20 Hz).
- Expose selected signals, layout mode, time window, and Y-scale mode `StateFlow`s backed by `AppPreferences`.
- Collect `displayPacer.latestFrame` (on `Dispatchers.Default` in `viewModelScope`) + a 20 Hz fallback ticker when no radar frame has arrived in `> 60 ms` so IMU/GNSS signals still stream smoothly on bench without radar attached.

---

### 3. `CHART` Dashboard Card & Renderer (`ui/screens/` & `ui/components/`)

#### [NEW] [SignalChartCanvas.kt](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/SignalChartCanvas.kt)
- Pure, zero-allocation Skia `Canvas` oscilloscope renderer:
  - `.graphicsLayer()` + `.clearAndSetSemantics {}` to isolate redraws from the Compose layout/semantics tree.
  - Pre-allocated `Paint` (grid, zero-line, axis text, legend text, trace stroke, cursor hairline, callout pill) and reusable `android.graphics.Path` objects.
  - Renders `STACKED`, `GROUPED_BY_UNIT`, and `OVERLAY` (physical or normalized `%`) seamlessly using a unified `ChartLane` model.
  - Supports continuous lines and step-function traces (`ADAS FSM`, `FCW Stage`, `Brake`, `Motion State`).
  - Handles multi-touch pinch zoom (X & Y), horizontal pan (auto-pausing live scroll), tap-to-place measurement crosshair cursor, and double-tap reset via `pointerInput`.

#### [NEW] [ChartDashboardCard.kt](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/screens/ChartDashboardCard.kt)
- Main `CHART` tab screen hosting:
  1. **Compact Single-Row Toolbar:** `[☰ Signals (N)]`, `STACK | UNIT | OVER`, Time Window chips (`5s`, `15s`, `30s`, `60s`, `120s`), `AUTO | FIX`, `LIVE / PAUSE`, `FIT`, and optional `Clear` buffer button. All buttons enforce `maxLines = 1, softWrap = false`.
  2. **Collapsible Signal Selector Sidebar (`ChartSignalSidebar`):**
     - 1-tap preset chips (`ACC`, `FCW`, `Sync`, `DSP`) + `Clear`.
     - Collapsible category accordions (`ADAS / Lead`, `Ego CAN`, `Tracker & DSP`, `Phone IMU`, `GNSS`) showing selected counts.
     - Color-coded signal toggles with monospace live values (4 Hz).
     - Responsive behavior: docked side panel in Landscape (`196 dp`), dismissible overlay drawer in Portrait (`220 dp`).
  3. **Empty-State Guidance:** Clean dark prompt if user unchecks all signals (`"Select signals from the sidebar or tap a preset"`).

#### [MODIFY] [MainActivity.kt](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/MainActivity.kt)
- Add `CHART("Chart", Icons.Default.ShowChart)` to `CockpitTab` (placed right after `SBS`, before `SESSION`).
- Mount `CockpitTab.CHART -> ChartDashboardCard(viewModel = viewModel)` in the single-tab composition host.
- Upgrade Portrait `PrimaryTabRow` (`MainActivity.kt:614`) to `PrimaryScrollableTabRow(selectedTabIndex = currentTabIndex, edgePadding = 4.dp, ...)` so all 8 tabs remain single-line and never wrap/clip on narrow screens.

---

### 4. Documentation Update

#### [MODIFY] [01_ARCHITECTURE_AND_STORAGE.md](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/context/01_ARCHITECTURE_AND_STORAGE.md)
- Document the new `CHART` cockpit tab (`ChartDashboardCard`, `SignalChartCanvas`, `SignalChartRingBuffer`) in the UI component mapping.

---

## Verification Plan

### Automated JVM Unit Tests
#### [NEW] [SignalChartRingBufferTest.kt](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/chart/SignalChartRingBufferTest.kt)
- Verify ring buffer wrap-around beyond `capacity` (`2400` samples) preserves chronological order and exact values.
- Verify `NaN` handling for missing `canInputs` / `canOutputs` / `gnssFix` and `Float.POSITIVE_INFINITY` TTC/TTI clamping.
- Verify `computeNiceAxisTicks` and `computeAutoBounds` for constant signals, negative-to-positive ranges, and step signals.
- Verify `decimateMinMax` preserves sharp 1-sample impulse spikes when downsampling 2,400 points to 400 pixels.
- Verify `extractSignalsInto` maps `RadarFrame` (TLV 1–6), `ImuTelemetryState`, and `GnssFix` accurately (including closest in-path target derivation).

Run exact verification command (using Android Studio JBR + `--no-daemon`):
```powershell
$jbr = "C:\Users\rakadu1.AHEAD\Android_Studio\android-studio-quail4-windows\android-studio\jbr"
$env:JAVA_HOME = $jbr
./gradlew --no-daemon "-Dorg.gradle.java.home=$jbr" testDebugUnitTest
```

### Manual On-Device Verification (User)
1. Launch app in Landscape & Portrait: confirm all 8 tabs render cleanly with zero text wrap/clipping.
2. Open `CHART` tab with radar connected (and without radar for IMU/GNSS fallback): verify smooth 20 Hz scrolling traces with crisp Y-axis ticks, X-time labels, and lane legends.
3. Test all three layout modes (`STACK`, `UNIT`, `OVER`), 1-tap presets (`ACC`, `FCW`, `Sync`, `DSP`), and sidebar open/collapse.
4. Test pinch-to-zoom (X and Y), drag-to-pan (auto-pause + history scrub back through 2 minutes), tap measurement crosshair cursor across stacked lanes, and `LIVE` / `FIT` recovery.
5. Verify via wireless ADB `logcat -s UiPerf:D` during active recording on `CHART` tab that `slow33` remains near `0%` and zero `DisplayPacer` or radar UART drops occur.
