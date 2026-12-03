# Feasibility Report: OpenGL ES 3.0 for Camera Overlay & App-Wide UI Rendering

**Date:** 2026-11-27  
**Scope:** [`ViewfinderRadarOverlay.kt`](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/ViewfinderRadarOverlay.kt) and all 8 Compose `Canvas` surfaces in `com.bajajauto.roadsense.ui`  
**Verdict:** **NO — Do NOT migrate `ViewfinderRadarOverlay` or other HUD `Canvas` surfaces to `GLSurfaceView`.** Keep Tier C OpenGL ES 3.0 scoped strictly to the standalone Radar BEV viewport (`RadarGlBevView`) and future 3D BEV mesh upgrades.

---

## 1. Is OpenGL Needed for the Camera Overlay (`ViewfinderRadarOverlay.kt`)?

### Short Answer: **No.**
The historical bottleneck in `ViewfinderRadarOverlay` was **already resolved** in earlier optimization passes (`0cdb9a3` / `49ca892`), and migrating it to `GLSurfaceView` would introduce **severe Android `SurfaceView` Z-order and HWC hardware conflicts** without meaningful frame-time savings.

### 1.1 Why It Is Already Fast Today (`0.38–0.41 ms`)
Auditing [`ViewfinderRadarOverlay.kt`](file:///C:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/components/ViewfinderRadarOverlay.kt) confirms:
1. **Static Range Arcs & FOV Rays Cached Offscreen:** `10m/30m/60m/120m` dashed arcs and `±60°` rays are rasterized once into `projectionCache.cachedArcsBitmap` (`ImageBitmap`) whenever calibration/intrinsics/dimensions change, then blitted in 1 call (`drawImage(it)`).
2. **Low Primitive Count in Default Modes:** `TRACKS_LOLLIPOP_80M` and `SIMPLE_BOXES_80M` project only `TLV 3` tracked objects (`<= 80 m`, `includeFootprints = false`) — typically **1–12 targets** (`0.38–0.41 ms` measured `DRAW_OVERLAY`), not 200+ raw points.
3. **Zero Per-Frame Allocations:** `Path`, `Stroke`, `PathEffect`, and `Paint` objects are hoisted via `remember(...)` outside `Canvas`, with `LollipopProjectionCache` memoizing identical frames.

### 1.2 Why `GLSurfaceView` on Top of Camera2 Is Risky on Android (`SM-M325F`)
* **Double-`SurfaceView` Z-Order Conflict:** Camera2 already renders onto a `SurfaceView` (`AutoFitSurfaceView` in `PersistentCameraViewportHost.kt`). Placing a second transparent `GLSurfaceView` on top forces `SurfaceFlinger` to stack two hardware overlay planes:
  * `setZOrderOnTop(true)` covers Compose floating controls (`EXIT`, `REC`, `Tune`, `QuickNudgeBar`, tap-focus reticle), breaking touch UI.
  * `setZOrderMediaOverlay(true)` risks flickering/wrong Z-ordering against `AutoFitSurfaceView` across tab switches (`Camera`, `SBS`, `Calibration`, `FullscreenCameraPreview`, `FullscreenSbsPreview`) and consumes scarce Exynos/Mali HWC overlay planes.
* **Scroll Container Breakage:** `CameraDashboardCard` embeds `ViewfinderRadarOverlay` inside a `verticalScroll()` portrait layout, where `SurfaceView` punch-holes lag behind Compose scroll offsets.

### 1.3 Better Alternative If `RAW_POINTS_LEGACY` Density Ever Grows
If future use cases require projecting `200–500` raw `TLV 1` points over the camera viewfinder, batching those points in Skia using **`nativeCanvas.drawPoints(...)`** (3 batched calls by Doppler/color, identical to Tier A BEV) delivers sub-millisecond drawing **inside the existing `Canvas` without any `SurfaceView` Z-order conflict**. (If true shader-driven camera AR is ever required later, a `TextureView` + `EGL` renderer — not `GLSurfaceView` — is required so Compose overlays and scrolling still composite properly.)

---

## 2. App-Wide Audit of All Rendering Surfaces

| UI Surface / File | Refresh Rate | Current Backend | Primitive Load | OpenGL ES 3.0 Feasibility | Verdict |
|---|---|---|---|---|---|
| **`RadarBevPlot` (`RadarGlBevView`)** | 20–22 Hz + 60 Hz touch | **GLES 3.0 (`GLSurfaceView`)** + Skia A/B | High (50–500+ pts, 3D orbit, stixels, colormaps, decay) | **Production Ready** (`1.09 ms` P50, `0` drops) | **KEEP GLES 3.0** |
| **`ViewfinderRadarOverlay`** (Camera / SBS / Calib) | 20 Hz (gated when HUD OFF) | Skia `Canvas` + cached arcs bitmap | Low (1–12 tracks/boxes; `0.38–0.41 ms`) | **Poor (`GLSurfaceView`):** conflicts with Camera2 `AutoFitSurfaceView` + `verticalScroll` + floating pills | **KEEP SKIA** (batch `drawPoints` if raw mode scales) |
| **`FullscreenCalibrationStudio`** (Horizon / Reticle) | Gesture-driven | Skia `Canvas` | Very low (~15 lines + text) | **Poor:** sits over Camera2 `SurfaceView` + interactive Compose controls | **KEEP SKIA** |
| **`PhoneOrientation3DVisualizer`** (IMU tab 3D cube) | ~20–30 Hz (when IMU tab active) | Skia `Canvas` 3D projection | Very low (1 phone cuboid + axes) | **Optional (`TextureView` + EGL):** only worthwhile if upgrading to lit/textured 3D vehicle CAD meshes | **KEEP SKIA** for now |
| **`LiveMetricsBar` (`LiveMetricsCanvasHud`)** | 1 Hz | Skia `Canvas` | 5 pills + monospace text (`0.28 ms`) | **Not Feasible:** global top bar above `HorizontalPager`; `SurfaceView` breaks layout | **KEEP SKIA** |
| **`RadarTelemetryStripCanvas`** (`RadarDashboardCard`) | 5 Hz | Skia `Canvas` | 1 rounded rect + 2 strings | **Not Feasible:** sits inside scrollable `Column` | **KEEP SKIA** |
| **`ImuDashboardCard`** (`AxisBarRow`, `AttitudeGaugeRow`) | ~20 Hz (IMU tab only) | Skia `Canvas` | 3 bars + 3 gauge boxes | **Not Feasible:** sits inside `verticalScroll()` | **KEEP SKIA** |

---

## 3. Recommended High-Value Future Uses of OpenGL ES 3.0

Rather than replacing lightweight `Canvas` HUD widgets, extend the existing **`ui/components/gl/`** engine where GPU shaders provide unique value:
1. **3D Instanced Vehicle Meshes in `RadarGlBevRenderer`:** Replace wireframe `TLV 3` track boxes in 3D mode with instanced low-poly shaded car/bike/truck meshes aligned to `-track.orientationDeg`.
2. **GPU Occupancy / Ground Heatmaps in 3D BEV:** Render a scrolling ground-plane radar occupancy grid or path-prediction ribbon directly inside `GRID_3D_FRAGMENT_SHADER`.
3. **Offscreen EGL Video Burn-In / Export (Optional):** If on-device MP4 export with baked-in HUD/lollipops is ever added, an offscreen `EGL` + `MediaCodec` shader pipeline avoids CPU `Bitmap` readback.
