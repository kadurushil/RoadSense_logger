# Plan #138: Foxglove-Style "CUSTOM" Multi-Panel Cockpit Card — Feasibility Report & Implementation Plan (v2 — Updated with User Feedback)

## 1. Executive Feasibility Verdict

> [!TIP]
> **Verdict: HIGHLY FEASIBLE — Low–Medium Difficulty (~1–2 focused sessions for complete MVP + Fullscreen + Snap Templates + Presets).**
> With your decision to **mirror configurations directly from the main tabs** ("Zero-Chrome Drive Cockpit"), complexity drops even further: we reuse `RadarViewModel` + `DebugToggles` + `AppPreferences` as the single source of truth, eliminating duplicated per-panel toolbars while giving ~95% of screen pixels to live visuals.

### Difficulty & Complexity Breakdown

| Dimension | Rating | Why |
| :--- | :---: | :--- |
| **Layout Engine (Binary Split Tree + Win11 Snap Templates)** | **Low** | Recursive `Split` / `Leaf` (`EMPTY` or populated) tree in Jetpack Compose with visual Windows 11 Snap-Grid templates (2, 3, 4 panels) + `org.json` persistence. |
| **Zero-Chrome Main-Tab Config Mirroring** | **Low** | `RadarBevPlot`, `ChartGlView`, and `ViewfinderRadarOverlay` already read 100% of their settings from `RadarViewModel` & `DebugToggles` — zero settings duplication! |
| **Hardware Surface Coexistence (`GLSurfaceView` + Camera)** | **Medium** | Strict singleton caps (max 1 Camera, max 1 Radar BEV, max 1 Chart; max 4 total panels) keep total hardware planes `<= 3` within Android HWC2 limits. |
| **Interactive Ghost-Line Resizing (Edit Mode Only)** | **Medium** | Cyan preview line during drag commits clamped `splitRatio` (`0.20f..0.80f`) on `onDragEnd`, preventing 60 Hz `surfaceChanged` flicker on `GLSurfaceView` / `AutoFitSurfaceView`. |
| **CPU / Thermal Impact** | **Low–Medium** | Both `RadarGlBevView` and `ChartGlView` run `RENDERMODE_WHEN_DIRTY` (event-driven, zero idle spin) and pause automatically (`onPause()`) when off the `Custom` tab. |

---

## 2. Finalized Design Decisions (Aligned with Your Feedback)

1. **Tab Position (`CockpitTab`):** Keep `SBS` intact as its own tab and place `Custom` right beside it:
   **`Radar → Camera → SBS → Custom → Chart → Vision → CANedge → GNSS → IMU → Storage`**
2. **Best of Both Worlds — Built-In Starter Presets + Windows 11 Snap-Layout Picker:**
   - **Out-of-the-box Built-In Presets (1-tap ready):**
     1. **`Radar + Chart`** *(Default)*: 55% `RADAR_BEV` | 45% `SIGNAL_CHART`
     2. **`Cam + Radar + Chart`**: Left 45% `CAMERA_HUD` | Right 55% stacked (`RADAR_BEV` / `SIGNAL_CHART`)
     3. **`Radar + Telemetry`**: Left 65% `RADAR_BEV` | Right 35% stacked (`IMU_MINI` / `CAN_MINI`)
   - **Windows 11 Snap-Layout Visual Template Picker (`Layouts` in Edit Mode):**
     Tap `Layouts` → pick panel count & visual wireframe (just like Windows 11 Snap Layouts):
     - **2 Panels:** `[ 1 | 2 ]` (50/50), `[ 1 | 2 ]` (65/35), `[ 1 / 2 ]` (Top/Bottom)
     - **3 Panels:** `[ 1 | 2 / 3 ]` (1 Left + 2 Stacked Right), `[ 1 / 2 | 3 ]` (2 Stacked Left + 1 Right), `[ 1 | 2 | 3 ]` (3 Side-by-Side), `[ 1 + 2 / 3 ]` (2 Top + 1 Bottom)
     - **4 Panels:** `[ 1 | 2 / 3 | 4 ]` (2×2 Quad Grid)
     - Selecting a template creates slots (starting as tappable `+ Add Panel` empty slots or keeping current panels in order). Once slots are filled, cyan ghost-line resize handles let you fine-tune every ratio!
3. **Zero-Chrome Main-Tab Config Mirroring:**
   - Configure Radar (range, 3D/2D, colormap, point shape/size, Onb/Cust/Dual, DOGMa, structures) on the **`Radar`** tab.
   - Configure Chart (selected signals, preset `ACC/FCW/Sync/DSP`, grouped/overlaid layout, time window, Y-scale) on the **`Chart`** tab.
   - Configure Camera HUD (overlay ON/OFF, `Tracks <80m`/`Boxes <80m`/`Raw Points`, `Cam:Onb/Cust/Dual`, AI Vision, calibration, focus/AE) on the **`Camera`** tab.
   - Switch to **`Custom`** for the drive → every panel mirrors those exact live settings with **zero redundant toolbars** (only a tiny 14 dp translucent corner status badge like `RAD 3D • 60m • Cust`, `CHART • 10s`, `CAM • Dual`).
   - In **`EDIT` mode**, each panel header also includes a 1-tap **⚙ Config shortcut** that jumps directly to that sensor's main tab (`Radar` / `Chart` / `Camera`) to tweak settings and jump right back!
4. **Edit-Mode-Only Resizing & Panel Actions:**
   - **Drive Mode (`EDIT` OFF):** Dividers are thin `2 dp` dark hairlines (non-draggable — zero accidental layout shifts on bumpy roads); 100% of touches inside panels go to 3D orbit/pan/zoom or chart scrub/zoom.
   - **Edit Mode (`EDIT` ON):** Dividers widen to `12 dp` interactive cyan handles (ghost-line preview during drag → commit ratio on release), and each pane displays a compact translucent overlay bar (`Swap`, `⚙ Config`, `Split H`, `Split V`, `Remove`).

---

## 3. Deep-Dive Hardware & Android Rendering Constraints

### Constraint A: Concurrent `SurfaceView` / `GLSurfaceView` HWC2 Plane Budget
1. [AutoFitSurfaceView.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/camera/AutoFitSurfaceView.kt#L25): `setZOrderMediaOverlay(false)` (bottom HWC plane, singleton host in `MainActivity`).
2. [RadarGlBevView.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/gl/RadarGlBevView.kt#L388): `GLSurfaceView`, `setZOrderMediaOverlay(true)`, `RENDERMODE_WHEN_DIRTY`.
3. [ChartGlView.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/gl/ChartGlView.kt#L323): `GLSurfaceView`, `setZOrderMediaOverlay(true)`, `RENDERMODE_WHEN_DIRTY`.

> [!IMPORTANT]
> **Hard Guarantees Enforced by `CustomLayoutTreeOps`:**
> - **Disjoint rectangles:** Binary split-tree layout guarantees zero overlap between sibling `GLSurfaceView`s.
> - **Hardware Singleton Caps:** Max **1 Camera**, max **1 Radar BEV**, and max **1 Chart** per layout (max **4 panels total**). Total hardware surfaces stay `<= 3` (well within Exynos/Snapdragon HWC2 limits), and [PersistentCameraViewportHost.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/PersistentCameraViewportHost.kt) keeps `MediaRecorder` H.264 recording 0-drop across tab & fullscreen transitions.

### Constraint B: Main-Tab Configuration Mirroring Map (Zero Duplication)

| Custom Panel | Underlying Renderer | Shared Live State Mirrored Automatically |
| :--- | :--- | :--- |
| **`RADAR_BEV`** | `RadarBevPlot(showChrome = false)` → `RadarGlBevView` | `radarMaxRange`, `radarDynamicOnly`, `radarMinSnrFilter`, `DebugToggles.*` (3D/2D, AR, colorMode, colormap, shape, size, decay, stixels, lanes, `bevTrackerSourceMode`, DOGMa, structures) |
| **`SIGNAL_CHART`** | `ChartGlView` / `SignalChartCanvas` (zero-chrome wrapper) | `chartSelectedSignals`, `chartLayoutMode`, `chartTimeWindowSec`, `chartYScaleMode`, `signalChartBuffer` |
| **`CAMERA_HUD`** | `bindPersistentCameraViewport("CustomCam")` + `IsolatedVisionDetectionOverlay` + `ViewfinderRadarOverlay` | `isRadarOverlayEnabled`, `isRadarArcsEnabled`, `hudOverlayMode`, `cameraTrackerSourceMode`, `calibrationParams`, `activeIntrinsics`, `visionUiState`, camera resolution/FPS/focus/AE |
| **`TELEMETRY_SUMMARY`** | Pure Compose Canvas/Text card (0 `SurfaceView`s) | Live ADAS/FCW/ACC, Ego speed/yaw, Custom Tracker ms & track counts |
| **`IMU_MINI`** | Pure Compose card (0 `SurfaceView`s) | `imuTelemetry` (roll/pitch/yaw, accel/gyro rates, Hz) |
| **`GNSS_MINI`** | Pure Compose card (0 `SurfaceView`s) | `gnssState` (speed km/h, SVs, accuracy, lat/lon) |
| **`CAN_MINI`** | Pure Compose card (0 `SurfaceView`s) | VCU CAN speed/yaw/steering + `canedgeSyncStats` |
| **`EMPTY`** | Placeholder card (shown when a Snap template has unfilled slots) | Tappable **`+ Add Panel`** button opening the panel picker |

---

## 4. Architecture: Binary Split Tree + Snap Templates

```mermaid
flowchart TD
    Snap["Win11 Snap Template Picker (2 / 3 / 4 panes)"] -->|Instantiates| Tree["CustomLayoutNode Tree"]
    Preset["Built-in Starter Presets"] -->|Loads| Tree
    Tree --> Split["Split (HORIZONTAL / VERTICAL, ratio 0.20..0.80)"]
    Split --> First["Child Node (Leaf or Split)"]
    Split --> Second["Child Node (Leaf or Split)"]
    First --> Host["CustomPanelHost (Mirrors Main-Tab Config)"]
```

### Data Model (`CustomLayoutModels.kt`)
```kotlin
enum class CustomPanelType(
    val title: String,
    val shortLabel: String,
    val isHardwareSingleton: Boolean,
    val sourceTab: CockpitTab? = null
) {
    EMPTY("Empty Slot", "Empty", isHardwareSingleton = false, sourceTab = null),
    RADAR_BEV("Radar 3D / 2D BEV", "Radar", isHardwareSingleton = true, sourceTab = CockpitTab.RADAR),
    SIGNAL_CHART("Live Signal Chart", "Chart", isHardwareSingleton = true, sourceTab = CockpitTab.CHART),
    CAMERA_HUD("Camera + Radar HUD", "Camera", isHardwareSingleton = true, sourceTab = CockpitTab.CAMERA),
    TELEMETRY_SUMMARY("ADAS & Ego Telemetry", "Telem", isHardwareSingleton = false, sourceTab = CockpitTab.RADAR),
    IMU_MINI("IMU Attitude & Gyro", "IMU", isHardwareSingleton = false, sourceTab = CockpitTab.IMU),
    GNSS_MINI("GNSS Speed & Fix", "GNSS", isHardwareSingleton = false, sourceTab = CockpitTab.GNSS),
    CAN_MINI("VCU CAN & CANedge", "CAN", isHardwareSingleton = false, sourceTab = CockpitTab.CANEDGE)
}

enum class SplitDirection { HORIZONTAL, VERTICAL }

enum class SnapTemplate(val label: String, val panelCount: Int) {
    TWO_SPLIT_50_50("2 • 50 / 50", 2),
    TWO_SPLIT_65_35("2 • 65 / 35", 2),
    TWO_STACKED("2 • Top / Bot", 2),
    THREE_LEFT_TWO_RIGHT("3 • 1L + 2R", 3),
    THREE_TWO_LEFT_ONE_RIGHT("3 • 2L + 1R", 3),
    THREE_COLUMNS("3 • Columns", 3),
    THREE_TWO_TOP_ONE_BOT("3 • 2T + 1B", 3),
    FOUR_QUAD_GRID("4 • 2×2 Grid", 4)
}
```

---

## 5. Proposed Changes (Phased Implementation)

### Phase A: Core Split-Tree Engine, Snap Templates & Persistence (`ui/custom/`)
- #### [NEW] `app/src/main/java/com/bajajauto/roadsense/ui/custom/CustomLayoutModels.kt`
  - Defines `CustomPanelType` (including `EMPTY` and `sourceTab` link for 1-tap config jump), `SplitDirection`, `CustomLayoutNode` (`Leaf`/`Split`), `CustomLayoutPreset`, `SnapTemplate`, and the 3 built-in starter presets.
- #### [NEW] `app/src/main/java/com/bajajauto/roadsense/ui/custom/CustomLayoutTreeOps.kt`
  - Pure immutable tree operations (100% JVM unit-testable):
    - `countLeaves(root)`, `usedSingletonTypes(root)`, `orderedPanels(root)`
    - `applySnapTemplate(template, existingRoot, preservePanels)` — builds the chosen Win11 Snap tree, preserving placed panels in slot order and filling remaining slots with `EMPTY` (or starting blank when requested)
    - `splitLeaf(root, leafId, direction, newPanelType)` (enforces `maxPanels = 4` & hardware singleton rules)
    - `removeLeaf(root, leafId)` (promotes sibling cleanly; blocks deleting the last remaining leaf)
    - `replaceLeaf(root, leafId, newPanelType)`
    - `updateSplitRatio(root, splitId, newRatio)` (clamps `[0.20f, 0.80f]`)
- #### [NEW] `app/src/main/java/com/bajajauto/roadsense/ui/custom/CustomLayoutJson.kt`
  - Zero-dependency `org.json` serializer/deserializer with safe fallback to built-in defaults.
- #### [MODIFY] [AppPreferences.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/storage/AppPreferences.kt)
  - Persist `customLayoutsJson` and `activeCustomLayoutId`.
- #### [MODIFY] [RadarViewModel.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/RadarViewModel.kt)
  - Expose `customLayouts`, `activeCustomLayout`, `isCustomFullScreen`, and layout actions (`selectCustomLayout`, `applySnapTemplate`, `splitCustomPanel`, `removeCustomPanel`, `replaceCustomPanel`, `resizeCustomSplit`, `resetCustomLayout`, `saveCustomLayoutAs`, `deleteCustomLayout`).

---

### Phase B: Zero-Chrome Embeddable Panel Wrappers (`ui/custom/panels/`)
- #### [NEW] `app/src/main/java/com/bajajauto/roadsense/ui/custom/panels/CustomPanelHost.kt`
  - Zero-chrome Drive Mode renderers mirroring main-tab settings:
    - `RADAR_BEV`: `RadarBevPlot(viewModel = viewModel, showChrome = false, ...)` + tiny corner badge (`RAD 3D • 60m • Cust`).
    - `SIGNAL_CHART`: Zero-chrome `CompactChartPanel` hosting `ChartGlView` (with `SignalChartCanvas` fallback), reading `chartSelectedSignals`, `chartLayoutMode`, `chartTimeWindowSec`, `chartYScaleMode` directly from `viewModel`, with only a subtle corner badge (`CHART • 4 sig • 10s`) and double-tap reset.
    - `CAMERA_HUD`: `CompactCameraHudPanel` binding `Modifier.bindPersistentCameraViewport("CustomCam", ...)` + `IsolatedVisionDetectionOverlay` + `ViewfinderRadarOverlay` (mirroring `isRadarOverlayEnabled`, `hudOverlayMode`, `cameraTrackerSourceMode`, calibration, Vision).
    - `TELEMETRY_SUMMARY`, `IMU_MINI`, `GNSS_MINI`, `CAN_MINI`: Ultra-compact zero-`SurfaceView` live telemetry cards.
    - `EMPTY`: Clean dashed-border `+ Tap to add panel` card.

---

### Phase C: Recursive Split Renderer, Win11 Snap Picker, Ghost Dividers & Fullscreen (`ui/screens/` & `ui/components/`)
- #### [NEW] `app/src/main/java/com/bajajauto/roadsense/ui/screens/CustomDashboardCard.kt`
  - Slim 26 dp top bar: Preset chips (`Radar+Chart`, `Cam+Rad+Ch`, `Rad+Telem`, + user presets), `Layouts` (Win11 Snap visual wireframe sheet), `EDIT` toggle, `Reset`, and `Fullscreen` button.
  - Recursive `CustomSplitTreeView`:
    - Drive Mode (`isEditMode = false`): `2 dp` non-draggable hairline dividers; 100% touch goes to panels.
    - Edit Mode (`isEditMode = true`): `12 dp` interactive cyan resize handles with **ghost-line overlay during drag** and clean `onDragEnd` ratio commit; translucent panel edit header (`Swap`, `⚙ Config` → jumps to source tab, `Split H`, `Split V`, `× Remove`).
  - Modal **Win11 Snap-Layout Visual Picker** (drawn cleanly with tiny Canvas wireframes grouped by 2 / 3 / 4 panels, plus a "Start Blank" toggle vs "Keep Current Panels").
  - Modal **Panel Picker Sheet** showing all panel types with disabled `"Already placed"` badges for active hardware singletons (`Camera`, `Radar`, `Chart`).
- #### [NEW] `app/src/main/java/com/bajajauto/roadsense/ui/components/FullscreenCustomCockpit.kt`
  - Edge-to-edge fullscreen Custom Cockpit hiding `LiveMetricsBar` and `CockpitTabNavigationBar` with a minimal translucent floating `EXIT` / Preset / `EDIT` / Bookmark pill (mirroring `FullscreenSbsPreview`).
- #### [MODIFY] [MainActivity.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/MainActivity.kt)
  - Add `CockpitTab.CUSTOM("Custom", Icons.Default.DashboardCustomize)` right after `SBS`.
  - Wire `CustomDashboardCard` (passing `onJumpToTab = { tab -> currentTabIndex = tab.ordinal }`) and `FullscreenCustomCockpit`.

---

## 6. Verification Plan

### Automated JVM Unit Tests
- #### [NEW] `app/src/test/java/com/bajajauto/roadsense/ui/custom/CustomLayoutTreeTest.kt`
  - Verify all 8 `SnapTemplate` topologies (panel counts, ratios, panel preservation vs blank start).
  - Verify `splitLeaf`, `removeLeaf` (sibling promotion + root protection), `replaceLeaf`, `updateSplitRatio` clamping `[0.20f, 0.80f]`, max-4-panel cap, hardware singleton enforcement (`CAMERA_HUD`, `RADAR_BEV`, `SIGNAL_CHART`).
  - Verify `CustomLayoutJson` round-trip serialization + corrupt JSON fallback recovery.
- Run:
  ```powershell
  $env:JAVA_HOME = "C:\Users\rakadu1.AHEAD\Android_Studio\android-studio-quail4-windows\android-studio\jbr"; ./gradlew testDebugUnitTest
  ```

### Manual On-Device Verification Checklist
1. Configure Radar (3D, Custom tracker, 60m) on **`Radar`** tab and signals (`ACC` preset, 10s) on **`Chart`** tab → switch to **`Custom`** → confirm default **`Radar + Chart`** preset mirrors both configs edge-to-edge with zero duplicate toolbars.
2. Tap **`EDIT`** → tap **`Layouts`** → select a 3-panel Win11 Snap template (`1 Left + 2 Stacked Right`) → tap empty slot to place `Camera + Radar HUD` → drag the cyan ghost divider and confirm flicker-free resize on release.
3. Tap **⚙ Config** on a panel in Edit Mode → confirm it jumps to the panel's main tab cleanly.
4. Start active recording on **`Custom`** with `Camera + Radar + Chart` → toggle **`Fullscreen Custom`** and switch tabs → verify **0 dropped MP4 frames** and check live CPU HUD (`%` + active cores).
5. Force-close and relaunch → verify custom layout & split ratios restore from `AppPreferences`.
