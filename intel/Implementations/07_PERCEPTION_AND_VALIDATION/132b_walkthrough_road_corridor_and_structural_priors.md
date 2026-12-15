# Walkthrough #132B — Occupancy-Grid Road Corridor & Structural Scene Priors

> **Plan:** [`132b_plan_occupancy_grid_road_corridor_and_structural_priors.md`](file:///C:/Users/rakadu1.AHEAD/.gemini/antigravity/brain/979d3c43-24d3-4231-a989-4ab1580a8f44/132b_plan_occupancy_grid_road_corridor_and_structural_priors.md)
> **Status:** **IMPLEMENTED & EXPORTED — READY FOR FOXGLOVE VISUAL REVIEW**

---

## 1. Empirical Grid-Shape Audit (Zero Manual Labeling)

Before locking thresholds, we measured isotropic `±1.0 m` connected-component shapes in [`StaticOccupancyGrid`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/occupancy_grid.py) across urban alley (`3000–3950`), stone-wall/truck (`5400–6250`, covering `video_frame_index 5864`), and highway/corner (`8600–9200`) segments of `session_20261209_172815`:

| Group | `N` | `area_m2` (P50 / P90) | `L_maj_m` (P50 / P90) | `L_min_m` (P50 / P90) | `min_abs_x` (P25 / P50 / P75) |
|---|---:|---:|---:|---:|---:|
| **Vision `car_small`** | `78` | `2.00 / 3.50` | `2.61 / 5.51` | `1.43 / 2.04` | `0.25 / 1.25 / 2.75 m` |
| **Vision `truck_bus`** | `13` | `15.75 / 17.75` | `8.74 / 9.62` | `5.38 / 5.69` | `1.25 / 1.25 / 1.75 m` |
| **Unmatched Wall/Bldg** | `2,833` | `2.00 / 7.50` | `3.05 / 7.31` | `1.52 / 3.41` | `2.75 / 4.75 / 8.25 m` |

- **Key Takeaway:** Parked shoulder trucks/buses have large radar footprints (`15.75 m²`) but encroach directly next to the lane (`min_abs_x` P50 = `1.25 m`, P75 = `1.75 m`), empirically validating the **`2.2 m` Hard Inner Safety Gate**.

---

## 2. Changes Implemented

- **[`road_corridor.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/road_corridor.py) (NEW):** `SceneStructureAnalyzer` with isotropic `±1.0 m` 2D CCL, analytic `2×2` PCA classification (`CLUTTER_BUILDING`, `CLUTTER_GUARDRAIL`), compact-pole isolation guard (`b_cnt <= 2` over `±1.5 m`), curvature-predicted ego centerline `x_c(y) = -0.5 * κ * y²`, row-by-row outward free-space ray-cast (`1..60 m`), asymmetric temporal smoothing, and `160×120` `zone_grid` (`ZONE_DRIVABLE_ROAD`, `ZONE_ROAD_BOUNDARY`, `ZONE_BEYOND_STRUCTURE`).
- **[`data_models.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/data_models.py):** Added `CLUTTER_BUILDING = 6`, `ZONE_*` constants, `RoadCorridorState`, `PointAnnotations.scene_zone`, and `PerceptionFrameResult.road_corridor`.
- **[`occupancy_grid.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/occupancy_grid.py):** Replaced rigid vertical-column guardrail check with `SceneStructureAnalyzer` and the Hard (`<= 2.2 m`) + Soft Dynamic (`ZONE_BEYOND_STRUCTURE`) two-tier static track gate.
- **[`physics_preprocessor.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/physics_preprocessor.py) & [`gtrack_dynamic_tracker.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/gtrack_dynamic_tracker.py):** Wired `zone_grid_prior` (`50 ms` warped) for facade breakout gating (`|world_vr| > 2.2 m/s` on `ZONE_ROAD_BOUNDARY`), behind-wall multipath tagging (`ZONE_BEYOND_STRUCTURE` → `MULTIPATH_MIRROR_WALL`), and zone-aware dynamic track birth/confirmation.
- **[`engine.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/engine.py) & [`replay_benchmark.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/replay_benchmark.py):** Added `/radar/road_corridor` (`foxglove.SceneUpdate` with translucent green drivable-road ribbon + crimson wall & purple building polylines) and packed `scene_zone` into byte 27 of `/radar/custom_point_ownership` (maintaining 28-byte stride).

---

## 3. Verification & Benchmark Results (`session_20261209_172815`, `28,176` Frames)

- **Unit Tests:** `19/19 OK` (`0.695s`) in [`test_perception_core.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tests/test_perception_core.py) (4 new Plan #132B regression tests: L-corner building, behind-wall mirror ghost, intersection side-alley opening, and shoulder parked truck) + `3/3 OK` (`1.173s`) in `tools/radar_characterization/tests`.
- **MCAP Export:** [`session_20261209_172815_dual_tracker.mcap`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/reports/phase2_benchmarks/session_20261209_172815_dual_tracker.mcap) exported in **`9.3 s`** (`raw_copy = 0.87 s | append_custom = 8.31 s`) with `/radar/custom_tracks = 28,176`, `/radar/custom_point_ownership = 28,176`, `/radar/custom_occupancy_grid = 7,044`, and **`/radar/road_corridor = 7,044`**.
- **Scorecard ([`bench_20261209_172815.json`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/reports/phase2_benchmarks/bench_20261209_172815.json)):**
  - **In-FOV Dynamic Unmatched FP:** improved further to **`59.62%`** (`41,680` evals vs. Onboard `66.22%` / `48,102` evals — **6.60 pp cleaner** than Onboard).
  - **Vision Recall:** Overall `65.13%` (Onboard `61.23%`), `20–40 m` `50.61%` (Onboard `46.85%`), `40–70 m` **`53.20%`** (Onboard `38.05%`), Lon/Lat MAE `1.800 m / 0.742 m`.
  - **Tuning Note for Visual Review:** `In-FOV Unmatched All (%)` is `76.18%` (open-road lateral cap was widened from `6.5 m` → `7.5 m` and `ZONE_ROAD_BOUNDARY` still permits small isolated boundary fragments); once you inspect `/radar/road_corridor` in Foxglove, we can tighten boundary-zone static suppression if desired.
