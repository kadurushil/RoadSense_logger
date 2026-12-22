# Plan #138 Walkthrough — Foxglove-Style `CUSTOM` Multi-Panel Cockpit Card

> **Status:** Implemented & verified on JVM (`249/249` unit tests passing, `compileDebugKotlin` clean). Ready for user APK build & on-device testing. All changes are left **uncommitted** awaiting your review.
> **Approved Plan:** [138_plan_custom_foxglove_cockpit_card.md](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/06_UI_AND_PERFORMANCE/138_plan_custom_foxglove_cockpit_card.md)

---

## 1. What Was Built

The new `Custom` tab sits directly after `SBS` (`Radar → Camera → SBS → Custom → Chart → Vision → CANedge → GNSS → IMU → Storage`) while keeping `SBS` completely intact.

### Key Capabilities Delivered
1. **Binary Split-Tree Engine (`ui/custom/`)**
   - Immutable `CustomLayoutNode` (`Leaf` / `Split`) with disjoint rectangles, max **4 panels**, and hardware singleton enforcement (at most **1** `CAMERA_HUD`, **1** `RADAR_BEV`, **1** `SIGNAL_CHART` per layout so concurrent hardware planes stay `<= 3` within Android HWC2 limits).
   - Pure operations in `CustomLayoutTreeOps`: `applySnapTemplate`, `splitLeaf`, `removeLeaf`, `replaceLeaf`, `updateSplitRatio` (clamped to `[0.20f, 0.80f]`), `canAssignPanel`, `orderedPanels`, and unique ID generation.
   - Zero-dependency `org.json` persistence in `CustomLayoutJson` with schema versioning, built-in preset merging, duplicate singleton sanitization, unknown panel fallback to `EMPTY`, and corrupt-JSON recovery.
2. **3 Built-In Starter Presets**
   - **Radar + Chart** (default): `55% RADAR_BEV | 45% SIGNAL_CHART`
   - **Cam+Rad+Ch**: `45% CAMERA_HUD | 55% (55% RADAR_BEV / 45% SIGNAL_CHART)`
   - **Radar + Telem**: `65% RADAR_BEV | 35% (50% IMU_MINI / 50% CAN_MINI)`
3. **Windows 11 Snap-Style Visual Layout Picker (`Layouts`)**
   - 8 Canvas-rendered layout templates grouped by 2, 3, and 4 panels (`50/50`, `65/35`, `Top/Bot`, `1L+2R`, `2L+1R`, `3 Cols`, `2T+1B`, `2×2 Grid`).
   - Includes a **"Keep currently placed panels"** toggle to migrate existing panels (with singleton deduplication) or start with blank `EMPTY` slots.
4. **Edit-Mode-Only Ghost-Line Resizing & Panel Actions**
   - **Drive Mode (`Edit` off):** Zero-chrome live views with thin `2 dp` non-draggable hairlines so bumpy drives never shift panels.
   - **Edit Mode (`Edit` on):** `12 dp` draggable handles with a cyan ghost preview line during drag, committing the clamped ratio only on `onDragEnd` (zero 60 Hz `SurfaceView` flicker). Each leaf exposes `Swap`, `Config` (jumps directly to the source main tab: `RADAR`, `CHART`, `CAMERA`, `IMU`, `GNSS`, `CANEDGE`), `Split H`, `Split V`, and `Remove`.
5. **Zero-Chrome Main-Tab Config Mirroring (`CustomPanelHost.kt`)**
   - All 8 panel types (`EMPTY`, `RADAR_BEV`, `SIGNAL_CHART`, `CAMERA_HUD`, `TELEMETRY_SUMMARY`, `IMU_MINI`, `GNSS_MINI`, `CAN_MINI`) read live `RadarViewModel` + `DebugToggles` + `AppPreferences` state directly.
   - `CAMERA_HUD` punches cleanly through a transparent split-tree container to `MainActivity`'s single persistent `AutoFitSurfaceView`, preserving H.264 recording, Vision detections, and Radar overlays (Onboard/Custom/Dual).
   - `RADAR_BEV` passes `showChrome = false, showLegend = false` so OpenGL ES 3.0 renders cleanly even in narrow portrait/split panes.
   - `SIGNAL_CHART` renders `ChartGlView` with `SignalChartCanvas` fallback.
6. **Edge-to-Edge Fullscreen Mode (`FullscreenCustomCockpit.kt`)**
   - `BackHandler` exit, transparent root for `CAMERA_HUD`, floating translucent top pill (`EXIT`, preset chips, `Layouts`, `Edit`/`Done`, and quick bookmark button calling `viewModel.markEvent()`).

---

## 2. Files Created & Modified

### New Files
- [CustomLayoutModels.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/custom/CustomLayoutModels.kt) — Panel types, split tree models, 8 Snap templates, 3 built-in starter presets.
- [CustomLayoutTreeOps.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/custom/CustomLayoutTreeOps.kt) — Pure tree ops, ratio clamping, max-4 cap, hardware singleton guards.
- [CustomLayoutJson.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/custom/CustomLayoutJson.kt) — Zero-dependency `org.json` serializer/deserializer with sanitization & fallback.
- [CustomPanelHost.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/custom/panels/CustomPanelHost.kt) — Zero-chrome embeddable wrappers for all 8 panel types.
- [CustomDashboardCard.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/screens/CustomDashboardCard.kt) — Tab toolbar, recursive `CustomSplitTreeView`, ghost-line `SplitResizeHandle`, Snap/Panel/Save dialogs.
- [FullscreenCustomCockpit.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/FullscreenCustomCockpit.kt) — Fullscreen transparent cockpit host with floating control pill.
- [CustomLayoutTreeTest.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/ui/custom/CustomLayoutTreeTest.kt) — 10 JVM unit tests covering templates, singleton dedup, split caps, sibling promotion, clamping, JSON round-trip, dirty-JSON sanitization, and corrupt fallback.

### Modified Files
- [AppPreferences.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/storage/AppPreferences.kt) — Added `customLayoutsJson` and `activeCustomLayoutId` persistence.
- [RadarViewModel.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/RadarViewModel.kt) — Added `isCustomFullScreen`, `customLayouts`, `activeCustomLayout`, and layout mutation/preset actions.
- [MainActivity.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/MainActivity.kt) — Added `CockpitTab.CUSTOM`, collected `isCustomFullScreen`, excluded it from `isVisionTabActive`, and wired `FullscreenCustomCockpit` & `CustomDashboardCard`.

---

## 3. Verification Performed

### Bug Caught & Fixed During Final Wiring
1. `FullscreenCustomCockpit.kt:213` called `viewModel.stampEventBookmark()`, which does not exist in `RadarViewModel`; updated to `viewModel.markEvent()` (matching `FullscreenSbsPreview.kt`).
2. `CustomLayoutTreeTest.kt:111` counted `rc_root` (a split node) alongside leaf nodes when checking leaf prefix counts; updated to assert `CustomLayoutTreeOps.countLeaves(four) == 4` and verify all 7 node IDs (4 leaves + 3 splits) are unique.

### Gradle Build & Unit Tests
```powershell
$env:JAVA_HOME = "C:\Users\rakadu1.AHEAD\Android_Studio\android-studio-quail4-windows\android-studio\jbr"
./gradlew testDebugUnitTest --console=plain
```
- **Result:** `BUILD SUCCESSFUL in 20s`
- **Kotlin compilation:** `compileDebugKotlin` & `compileDebugUnitTestKotlin` passed with zero errors.
- **Unit tests:** `249 / 249` passed (including all 10 tests in `CustomLayoutTreeTest`).
- **Rule 5.6 UI check:** Verified single-line `maxLines = 1`, `softWrap = false`, and `Modifier.weight(1f)` + `TextOverflow.Ellipsis` on buttons, pills, badges, and row headers.

---

## 4. On-Device Manual Test Checklist (For User Build)
1. **Default Preset (`Radar + Chart`):** Open `Custom` tab (right after `SBS`); verify GLES 3.0 3D Radar plot renders beside live Signal Chart with no flicker or toolbar clutter.
2. **Camera Hole-Punch (`Cam+Rad+Ch`):** Switch to `Cam+Rad+Ch`; confirm live camera preview punches through cleanly with Vision & Radar overlays while H.264 recording continues uninterrupted.
3. **Edit Mode Ghost-Line Resize:** Tap `Edit`, drag divider lines horizontally/vertically; verify cyan preview line tracks smoothly and panels resize only on release. Toggle `Done` and verify dividers ignore accidental drags.
4. **Snap Template Picker:** Tap `Layouts`; test switching to `2×2 Grid` with and without **"Keep currently placed panels"**. Verify singleton panels (`Camera`, `Radar`, `Chart`) cannot be placed twice.
5. **Config Jump & Persistence:** In Edit Mode, tap the gear icon on a panel to jump to its source tab, change a setting (e.g. chart signal or Radar layer), return to `Custom`, and verify the change mirrors automatically. Save a named preset, force-close the app, reopen, and confirm the saved preset persists.
6. **Fullscreen & Bookmark:** Tap `Full`, confirm edge-to-edge layout + floating pill + bookmark button work cleanly, and exit via `EXIT` or system Back button.
