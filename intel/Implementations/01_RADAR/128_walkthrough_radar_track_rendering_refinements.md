# Walkthrough: Radar Track Rendering Refinements

## Changes Made

### 1. Track Orientation Toggle (`Ori:Vel` / `Ori:Fix` / `Ori:UART`)
- Added `BevTrackOrientationMode` (`VELOCITY`, `FIXED`, `UART`) in [BevPanelSettings.kt](../../../app/src/main/java/com/bajajauto/roadsense/ui/components/gl/BevPanelSettings.kt), defaulting to **`VELOCITY`** and persisted via [AppPreferences.kt](../../../app/src/main/java/com/bajajauto/roadsense/storage/AppPreferences.kt) and [DebugToggles.kt](../../../app/src/main/java/com/bajajauto/roadsense/DebugToggles.kt).
- Updated [BevGlVertexPacker.kt](../../../app/src/main/java/com/bajajauto/roadsense/ui/components/gl/BevGlVertexPacker.kt) in `packFrame3D` so:
  - `VELOCITY`: aligns box yaw along `(vx, vy)` (`atan2(-track.vx, track.vy)`) when speed `>= 0.6 m/s`, holding `0°` parallel to ego `+Y` when slow/stationary to prevent stationary clutter jitter.
  - `FIXED`: keeps every 3D track box locked at `0°` yaw parallel to ego forward.
  - `UART`: uses raw firmware TLV 3 `orientationDeg` when explicitly selected for comparison.

### 2. Confirmed + Coasted Track Filter (`Conf Only` / `All Trk`)
- Added `isConfirmedOrCoasted` (`state == 3 || state == 4`) on `RadarTrack` in [RadarFrame.kt](../../../app/src/main/java/com/bajajauto/roadsense/models/RadarFrame.kt), preserving Confirmed (`3`) and Coasted (`4`) tracks while excluding Free (`0`), Tentative (`1`), and Dead (`5`) tracks.
- Propagated `bevConfirmedTracksOnly` uniformly across:
  - [BevTrackAssociator.kt](../../../app/src/main/java/com/bajajauto/roadsense/ui/components/gl/BevTrackAssociator.kt) so tentative clutter never steals `[FCW]` / `[ACC]` badges when enabled
  - OpenGL ES 3.0 2D & 3D BEV in [BevGlVertexPacker.kt](../../../app/src/main/java/com/bajajauto/roadsense/ui/components/gl/BevGlVertexPacker.kt), [RadarGlBevRenderer.kt](../../../app/src/main/java/com/bajajauto/roadsense/ui/components/gl/RadarGlBevRenderer.kt), and [RadarGlBevView.kt](../../../app/src/main/java/com/bajajauto/roadsense/ui/components/gl/RadarGlBevView.kt)
  - Skia 2D BEV fallback and BEV Bench/Fullscreen strips in [RadarBevPlot.kt](../../../app/src/main/java/com/bajajauto/roadsense/ui/components/RadarBevPlot.kt), [FullscreenSbsPreview.kt](../../../app/src/main/java/com/bajajauto/roadsense/ui/components/FullscreenSbsPreview.kt), and [FullscreenRadarBevPreview.kt](../../../app/src/main/java/com/bajajauto/roadsense/ui/components/FullscreenRadarBevPreview.kt)
  - Camera & SBS Viewfinder radar overlays in [SpatialProjectionEngine.kt](../../../app/src/main/java/com/bajajauto/roadsense/fusion/engine/SpatialProjectionEngine.kt) and [ViewfinderRadarOverlay.kt](../../../app/src/main/java/com/bajajauto/roadsense/ui/components/ViewfinderRadarOverlay.kt) (with `LollipopProjectionCache` invalidation on toggle change)

### 3. Removal of Oversized 3D ACC/FCW Ground Hexagons
- Removed `pushGroundHexOutline3D(track.x, track.y, 0.09f, maxOf(halfW, halfL) + 0.65f, ...)` in [BevGlVertexPacker.kt](../../../app/src/main/java/com/bajajauto/roadsense/ui/components/gl/BevGlVertexPacker.kt), retaining the red/cyan 3D wireframe box, filled ground footprint quad, velocity arrow, and `#TID [FCW]/[ACC]` billboard label.

---

## Verification Results

- **Added JVM Unit Tests:**
  - [BevGlVertexPackerTest.kt](../../../app/src/test/java/com/bajajauto/roadsense/ui/components/gl/BevGlVertexPackerTest.kt): Verifies `confirmedTracksOnly` filters `state=1` while keeping `state=3` & `state=4` in both 2D and 3D BEV, checks `BevTrackOrientationMode` (`VELOCITY` / `FIXED`), and asserts zero hexagon line emission (`lineVertexCount == 74`) on FCW targets.
  - [SpatialProjectionEngineTest.kt](../../../app/src/test/java/com/bajajauto/roadsense/fusion/SpatialProjectionEngineTest.kt): Verifies `calculateRadarLollipops(..., confirmedTracksOnly = true)` preserves `Confirmed (3)` and `Coasted (4)` while excluding `Tentative (1)` and `Dead (5)`.
- **Build & Test Command:**
  ```powershell
  $env:JAVA_HOME = "C:\Users\rakadu1.AHEAD\Android_Studio\android-studio-quail4-windows\android-studio\jbr"; ./gradlew testDebugUnitTest assembleDebug
  ```
  - **Result:** `BUILD SUCCESSFUL in 41s` (unit tests and debug APK build passed).
