# Radar Track Rendering Refinements: Orientation Toggle, Confirmed-Only Filter & ACC/FCW Hexagon Cleanup

> **Mirrored Plan:** `intel/Implementations/01_RADAR/128_plan_radar_track_rendering_refinements.md`

## Goal Description

Refine how TI mmWave radar EKF tracks (TLV Type 3) are filtered, oriented, and highlighted across RoadSense's BEV plots (OpenGL 2D/3D, Skia 2D) and Camera/SBS Viewfinder HUD:

1. **Eliminate Track Box Spinning (`BevTrackOrientationMode` Toggle):** Decouple 3D bounding-box heading from noisy firmware `orientationDeg` coming over UART (`0.1°` LSB in TLV Type 3). Provide a toggle to orient 3D track boxes either **aligned to the target's velocity vector** (with a low-speed standstill fallback to avoid stationary jitter), **fixed parallel to the ego boresight**, or **raw UART orientation** for diagnostic comparison.
2. **Confirmed-Only Track Filtering (`bevConfirmedTracksOnly` Toggle):** Add a toggle to filter out tentative/unconfirmed EKF tracks using the `RadarTrack.state` lifecycle field already decoded from UART TLV 3, applied consistently across 3D GL BEV, 2D GL BEV, Skia 2D BEV, and Camera/SBS Viewfinder overlays.
3. **Explain & Clean Up Oversized ACC/FCW Hexagons:** Document the exact parameters and rationale behind the cyan/red ground hexagons drawn under ACC/FCW tracks in 3D BEV, and remove or clamp them to reduce lane clutter.

---

## Findings on Point #3: Why ACC (Cyan) & FCW (Red) Hexagons Appear Oversized

> [!NOTE]
> **Exact Location & Parameters (`BevGlVertexPacker.kt:705-724`):**
> ```kotlin
> val halfW = (if (track.minorSize > 0.2f) track.minorSize else 0.40f).coerceIn(0.40f, 3.0f)
> val halfL = (if (track.majorSize > 0.2f) track.majorSize else 0.75f).coerceIn(0.75f, 8.0f)
> ...
> if (isFcw || isAcc) {
>     // Priority outer ground halo ring
>     pushGroundHexOutline3D(track.x, track.y, 0.09f, maxOf(halfW, halfL) + 0.65f, r, g, b, 0.80f)
> }
> ```
> - **Parameter used:** `radius = maxOf(halfW, halfL) + 0.65f` meters (`pushGroundHexOutline3D`, `HEX_SEGMENTS = 6`, drawn at `z = 0.09f`, `#FF1744` red for FCW or `#00E5FF` cyan for ACC).
> - **Why it looks disproportionately large:** `majorSize` (`halfL`) from TLV 3 is clamped up to `8.0 m` (`16 m` total length for trucks/multi-cluster targets), and the hexagon uses `maxOf(halfW, halfL) + 0.65f` uniformly as an isotropic **circular radius** in all directions (`diameter = 2 * (halfL + 0.65)` — up to **17.3 m wide** across neighboring lanes!), even though the actual target width (`halfW`) might only be `0.4–0.9 m`.
> - **Original Purpose:** Added as a ground-plane priority halo when porting 3D BEV to mirror the thin outer ring around 2D BEV circular dots (`+ 4.5 / 5.0 px`). In 3D mode, however, the ACC/FCW target's **wireframe box, filled ground footprint quad, velocity arrow, and `#ID [ACC]/[FCW]` billboard label** already turn bright cyan/red, making the isotropic ground hexagon redundant visual clutter.

---

## Open Questions

> [!IMPORTANT]
> **1. Default Orientation Mode when Disabling UART Orientation:**
> Should the default track orientation mode be **`VELOCITY` (`Ori:Vel`)** (box aligns with velocity `(vx, vy)` above `0.6 m/s`, falling back to `0°` parallel to ego when slow/stationary) or **`FIXED` (`Ori:Fix`)** (always parallel to ego `+Y`)? *(Recommended: Cycle chip `Ori:Vel` → `Ori:Fix` → `Ori:UART` defaulting to **`VELOCITY`**, so moving vehicles turn naturally along trajectories without spinning while stationary objects stay rock-solid parallel to ego.)*

> [!IMPORTANT]
> **2. Definition of "Confirmed" Track (`RadarTrack.state`):**
> Firmware TLV 3 `state` uses: `0: Free, 1: Tentative, 3: Confirmed, 4: Coasted, 5: Dead` (consistent with `RadarFrame.kt` and `tools/sync_and_process_sessions.py`). When **`Conf Only`** is ON, should **Coasted (`state == 4`)** tracks still be shown alongside **`state == 3` (`Confirmed`)** so targets don't flicker out for 1–2 frames during brief occlusion, or do you want **strictly `state == 3` only**? *(Recommended: `state == 3 || state == 4` for flicker-free continuity while dropping `0: Free`, `1: Tentative`, `2`, and `5: Dead`, with `isConfirmed` helper cleanly isolated.)*

> [!IMPORTANT]
> **3. ACC / FCW Hexagon Disposition:**
> Should we **remove the 3D ground hexagon completely** (keeping the cyan/red 3D wireframe box, filled ground footprint, velocity arrow, and `#ID [ACC]/[FCW]` label), OR **keep a tight fixed-margin wireframe/outline / toggle**? *(Recommended: **Skip/remove it altogether** — the bright `#00E5FF` / `#FF1744` 3D box, footprint quad, and `[ACC]/[FCW]` badge already give zero-clutter priority emphasis.)*

---

## Proposed Changes

```mermaid
flowchart LR
    A["AppPreferences + DebugToggles"] -->|"bevTrackOrientationMode, bevConfirmedTracksOnly"| B["RadarViewModel"]
    B --> C["RadarBevPlot / Fullscreen Chips"]
    B --> D["RadarGlBevView / Renderer (BevRenderConfig)"]
    D --> E["BevGlVertexPacker (2D & 3D)"]
    B --> F["RadarBevCanvas (Skia 2D)"]
    B --> G["ViewfinderRadarOverlay -> SpatialProjectionEngine"]
```

### 1. Settings, Persistence & ViewModel State

#### [MODIFY] `BevPanelSettings.kt`
- Add `BevTrackOrientationMode` enum (`VELOCITY`, `FIXED`, `UART`).

#### [MODIFY] `RadarFrame.kt`
- Add `isConfirmedOrCoasted: Boolean` on `RadarTrack`.

#### [MODIFY] `AppPreferences.kt`, `DebugToggles.kt`, `RadarViewModel.kt`
- Persist and expose `bevTrackOrientationMode` and `bevConfirmedTracksOnly`.

---

### 2. Shared Track Filtering & Orientation Math Across All Renderers

#### [MODIFY] `BevTrackAssociator.kt`
- Update `matchPacked(frame: RadarFrame?, confirmedOnly: Boolean = false)` so unconfirmed tentative tracks never claim FCW/ACC badges when `confirmedOnly` is enabled.

#### [MODIFY] `BevRenderConfig`, `RadarGlBevRenderer.kt`, `RadarGlBevView.kt`, `BevGlVertexPacker.kt`
- Compute 3D `yawRad` in `packFrame3D(...)` according to `trackOrientationMode` (`FIXED -> 0f`, `VELOCITY -> atan2(-vx, vy)` above `0.6 m/s`, `UART -> -orientationDeg`).
- Filter non-confirmed tracks in both `packFrame` (2D GL) and `packFrame3D` (3D GL).
- Remove `pushGroundHexOutline3D(track.x, track.y, 0.09f, maxOf(halfW, halfL) + 0.65f, ...)` in `packFrame3D`.

#### [MODIFY] `RadarBevPlot.kt`, `FullscreenSbsPreview.kt`, `FullscreenRadarBevPreview.kt`, `SpatialProjectionEngine.kt`, `ViewfinderRadarOverlay.kt`
- Apply `confirmedTracksOnly` consistently to Skia 2D BEV (`RadarBevCanvas`) and Viewfinder HUD overlays (`SpatialProjectionEngine` / `ViewfinderRadarOverlay` + cache key).
- Add **`Ori:Vel` / `Ori:Fix` / `Ori:UART`** and **`Conf Only` / `All Trk`** chips to the BEV / Fullscreen controls.

---

## Verification Plan

### Automated Tests
- Unit tests verifying `VELOCITY` / `FIXED` / `UART` orientation math, `confirmedTracksOnly` filtering across `BevTrackAssociator`, `BevGlVertexPacker` (2D/3D), and `SpatialProjectionEngine.calculateRadarLollipops`, plus ACC/FCW hexagon removal.
- `$env:JAVA_HOME = "C:\Users\rakadu1.AHEAD\Android_Studio\android-studio-quail4-windows\android-studio\jbr"; ./gradlew testDebugUnitTest assembleDebug`

### Manual Verification
- Verify in 3D/2D BEV + SBS + Viewfinder HUD on-device that track boxes stop spinning, tentative clutter hides cleanly when `Conf Only` is enabled, and ACC/FCW targets render cleanly without oversized hexagons.
