# Live 20 Hz Signal Chart (`CHART` Card) — Walkthrough

## Summary of Changes

Implemented a Vector vSignalyzer-inspired live 20 Hz multi-signal oscilloscope tab (`CHART`) across the RoadSense Android cockpit with zero impact on UART radar capture or video logging.

### 1. Signal Catalog & Lock-Free 2-Minute Ring Buffer
- **[ChartSignal.kt](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/chart/ChartSignal.kt):**
  - Defined 34 live signals organized into 5 engineering categories (`ADAS / Lead Target`, `Ego Vehicle CAN`, `Tracker & DSP`, `Phone IMU`, and `GNSS`), including step-function flags for discrete states (`ADAS FSM`, `FCW Stage`, `BSD Level`, `Brake`, `Motion State`).
  - Added 4 one-tap presets: **`ACC`**, **`FCW`**, **`Sync`**, and **`DSP`**.
  - Implemented zero-allocation `ChartSignalExtractor.extractInto(...)` with `Float.NaN` gap encoding for unavailable payloads, `Float.POSITIVE_INFINITY` TTC/TTI sanitization, and closest in-path target derivation (`|x| <= 2.2 m, y > 0.5 m`).
- **[SignalChartRingBuffer.kt](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/chart/SignalChartRingBuffer.kt):**
  - Pre-allocated `2,400`-sample circular buffer (`120 s` @ `20 Hz`, primitive `DoubleArray` + `FloatArray` channels, ~320 KB static footprint).
  - Implemented zero-GC `copyIntoScratch(...)` for live rendering and immutable `freezeSnapshot()` for paused history scrubbing.
  - Added `SignalChartMath`: lane grouping (`GROUPED_BY_UNIT`, `STACKED`, `OVERLAY` with automatic physical vs. normalized `%`), 1-2-5 nice-number axis ticks, auto-scaling with 12% headroom and flat-line span guards, and peak-preserving min-max column decimation.

### 2. Persistence & Always-On Background 20 Hz Sampler
- **[AppPreferences.kt](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/storage/AppPreferences.kt):** Persisted `chartSelectedSignals` (default `ACC` preset), `chartLayoutMode` (default **`UNIT` / `GROUPED_BY_UNIT`**), `chartTimeWindowSec` (default `15 s`), and `chartYScaleMode` (default `AUTO`).
- **[RadarViewModel.kt](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/RadarViewModel.kt):**
  - Wired `startSignalChartSampler()` on `Dispatchers.Default`, feeding `signalChartBuffer` directly from `displayPacer.latestFrame` (20 Hz) with an automatic 20 Hz fallback ticker when radar is disconnected so IMU & GNSS still plot live.
  - Exposed `chartSampleTick` (20 Hz, observed only inside `DrawScope`) and `chartLatestValues` (throttled to 4 Hz for sidebar numeric readouts).

### 3. Direct-Canvas Oscilloscope & `CHART` Cockpit Tab
- **[SignalChartCanvas.kt](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/SignalChartCanvas.kt):**
  - Hardware-isolated single Compose `Canvas` (`.graphicsLayer()`, `.clearAndSetSemantics {}`) with pre-allocated `Path`, `Paint`, and `ColumnBucket` scratch arrays.
  - Renders per-lane Y-axis gutters, units, dashed grids, zero lines, inline color-coded legends with live/cursor values and `min`/`max` stats, and bottom relative time axes.
  - Full multi-touch gesture handling: horizontal pinch = X-zoom (`2s..120s`), vertical pinch = Y-zoom, 1-finger drag = auto-pause & pan through the 2-minute buffer, tap = synchronized vertical measurement crosshair cursor across all lanes, double-tap = reset & resume live.
- **[ChartDashboardCard.kt](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/screens/ChartDashboardCard.kt):**
  - Compact single-row vSignalyzer toolbar (`[☰ N]`, `UNIT | STACK | OVER`, `5s..120s`, `Y:AUTO/FIX/MAN`, `LIVE/PAUSED`, `FIT`, `CLR`) with `maxLines = 1, softWrap = false`.
  - Collapsible signal selector sidebar (docked `204 dp` panel in Landscape; dismissible `244 dp` overlay drawer in Portrait) featuring 1-tap presets, collapsible category accordions with selected counts, and 4 Hz monospace live readouts.
- **[MainActivity.kt](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/MainActivity.kt):**
  - Added `CockpitTab.CHART` (`Icons.AutoMirrored.Filled.ShowChart`) and mounted `ChartDashboardCard`.
  - Upgraded Portrait `PrimaryTabRow` to `PrimaryScrollableTabRow` so all 8 tabs remain single-line and legible on compact phones.
- **[01_ARCHITECTURE_AND_STORAGE.md](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/context/01_ARCHITECTURE_AND_STORAGE.md):** Documented the new `CHART` tab and `chart/` package.

---

## Verification Results

### Automated JVM Unit Tests
- Added **[SignalChartRingBufferTest.kt](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/chart/SignalChartRingBufferTest.kt)** (`5` unit tests):
  - `ringBufferWrapsAroundAndPreservesChronologicalOrder` — **PASS**
  - `signalExtractorMapsAllSubsystemsAndSanitizesMissingOrInfiniteValues` — **PASS**
  - `buildLanesGroupsByUnitStacksAndOverlaysProperly` — **PASS**
  - `decimateMinMaxPreservesSingleSampleImpulseSpike` — **PASS**
  - `computeAutoBoundsAndNiceTicksHandleConstantAndSignedRanges` — **PASS**
- Command executed:
  ```powershell
  $jbr = "C:\Users\rakadu1.AHEAD\Android_Studio\android-studio-quail4-windows\android-studio\jbr"
  $env:JAVA_HOME = $jbr
  ./gradlew --no-daemon "-Dorg.gradle.java.home=$jbr" testDebugUnitTest
  ```
- **Observed Result:** `BUILD SUCCESSFUL in 21s` (`26 actionable tasks: 8 executed, 18 up-to-date`, `5/5` tests passing in `SignalChartRingBufferTest`, `0` warnings from added/modified files).

### Next Steps for On-Device Testing
1. Build and install the debug APK in Android Studio.
2. Open the **`Chart`** tab in Landscape (and Portrait to verify scrollable tabs + overlay signal drawer).
3. Verify default **`UNIT`** grouping with the `ACC` preset, try **`Sync`** (`CAN Speed` + `EKF Speed` + `GNSS Speed` overlaid in one `km/h` lane, `CAN Yaw Rate` + `Phone Gyro Z` in a second `deg/s` lane), and test pinch-zoom, drag-to-scrub pause, and tap crosshair measurement.
