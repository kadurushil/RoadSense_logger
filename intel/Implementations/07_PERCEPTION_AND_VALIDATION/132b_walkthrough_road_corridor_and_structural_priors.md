# Walkthrough #132B — Occupancy-Grid Road Corridor, Structural Scene Priors & Mutual Exclusion (v2)

> **Plan:** [`132b_plan_occupancy_grid_road_corridor_and_structural_priors.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/132b_plan_occupancy_grid_road_corridor_and_structural_priors.md)
> **Follow-Up Plan:** [`132c_plan_scene_classifier_pole_refinement_and_structural_fingerprints.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/132c_plan_scene_classifier_pole_refinement_and_structural_priors.md)
> **Status:** **IMPLEMENTED, COMMITTED (`7c88184`, `dbb2bc6`) & VERIFIED**

---

## 1. Complete Occupancy-Grid & Structural Scene Architecture

### A. `StaticOccupancyGrid` (`0.5 m` BEV Evidential Map)
Implemented in [`occupancy_grid.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/occupancy_grid.py):
- **Geometry:** `X ∈ [-30.0, +30.0] m` (`NX = 120`), `Y ∈ [0.0, +80.0] m` (`NY = 160`) → **`19,200` cells @ `0.5 m × 0.5 m`**.
- **Ego Compensation & Temporal Decay (20 Hz):**
  - Skips warping at standstill (ZUPT lock) for zero drift; otherwise inverse-warps all 7 flat `float32` feature layers (`log_odds`, `hits`, `snr_mean`, `snr_var`, `z_w_sum`, `z_val_sum`, `micro_dop_sq`).
  - Per-frame decay: `log_odds *= 0.965` (half-life ≈ `19.5` frames / `0.97 s`), `hits *= 0.97` (half-life ≈ `22.7` frames / `1.14 s`). Occupied threshold: `log_odds >= 2.0` and `hits >= 2.2` (saturated cell `8.0` lingers `~39` frames / `1.95 s` without hits).
  - **Free-Space Ray Carving:** Rays `>= 4.0 m` subtract `-0.14` at 6 intermediate samples (`0.20..0.88 × R`) to erode stale cells behind moving/cleared paths.

### B. `SceneStructureAnalyzer` (Single-Owner Masks, Two-Tier Gate & Persistent IDs)
Implemented in [`road_corridor.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/road_corridor.py):
1. **Empirical Grid-Shape Calibration (`session_20261209_172815`):**
   - Vision `car_small` (`N=78`): P50/P90 `area = 2.00 / 3.50 m²`, `L_min = 1.43 / 2.04 m`, `min_abs_x` P50 `= 1.25 m`.
   - Vision `truck_bus` (`N=13`): P50/P90 `area = 15.75 / 17.75 m²`, `L_maj = 8.74 / 9.62 m`, `min_abs_x` P50/P75 `= 1.25 / 1.75 m`.
   - Unmatched walls/buildings (`N=2,833`): `min_abs_x` P25/P50/P75 `= 2.75 / 4.75 / 8.25 m`.
2. **Hard + Soft Two-Tier Safety Gate:**
   - **Hard Inner Safety Gate (`HARD_INNER_GATE_M = 2.2 m`):** Any cluster encroaching within `<= 2.2 m` of the curvature-predicted ego centerline `x_c(y) = -0.5 * κ * y²` is **never** suppressed as a wall/building (protects parked trucks/buses on the shoulder and stalled vehicles).
   - **Soft Dynamic Road-Boundary Gate:** Row-by-row outward free-space ray-cast (`1..60 m` @ `1.0 m` bins) locates `x_left_wall_m(y)` and `x_right_wall_m(y)` with asymmetric EMA (`0.55` pull-in, `0.25` widen, opens cleanly after `3` missed frames at intersections). Static track promotion drops clusters in `ZONE_BEYOND_STRUCTURE` or `|x - x_c| > 7.5 m`.
3. **Strict Single-Owner Masks & Persistent IDs (`W1..`, `B1..`):**
   - Disjoint priority masks (`bldg_mask` → `wall_mask` → `bright_pole_exempt` → `road_obj_mask`) ensure zero cell overlap between buildings, walls, poles, and obstacles.
   - `WALL` requires `min_d_center >= 2.3 m` and elongated footprint; `BUILDING` requires `min_d_center >= 2.5 m` and `(l_min >= 2.4 m and area >= 8.5 m²)` or `(l_maj >= 4.5 m and l_min >= 2.6 m)`.
   - `wall_mask` runs `±2.0 m` longitudinal bridging + parallel-wall merging so a single thick wall emits **1** unified cuboid, tracked across frames via ego-warped centroids (`B1, B2…`, `W1, W2…`).
4. **Closed-Loop Stage Integration & Cross-Path Exclusion:**
   - [`physics_preprocessor.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/physics_preprocessor.py): Uses `50 ms` warped `zone_grid_prior` for `ZONE_ROAD_BOUNDARY` facade breakout (`|w_vr| > 2.2 m/s`) and tags `ZONE_BEYOND_STRUCTURE` dynamic points as `MULTIPATH_MIRROR_WALL`.
   - [`gtrack_dynamic_tracker.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/gtrack_dynamic_tracker.py): Blocks dynamic births in `ZONE_BEYOND_STRUCTURE`; requires `6` hits on `ZONE_ROAD_BOUNDARY`.
   - [`engine.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/engine.py): Suppresses stale static `S*` tracks within `1.5 m` of a mature confirmed moving `D*` track (`hits >= 5`, `world_spd >= 2.0 m/s`).

---

## 2. Foxglove Visualization Channels ([`replay_benchmark.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/replay_benchmark.py))

| Topic | Frequency | Contents |
|---|---|---|
| `/radar/custom_occupancy_grid` | `5 Hz` (stride `4`) | `foxglove.Grid` (`160×120` @ `0.5 m`), `occupancy` (`occ_prob > 0.55`) + `class_id` (`0..6` incl. `CLUTTER_BUILDING=6`) |
| `/radar/road_corridor` | `5 Hz` (stride `4`) | Smooth curved translucent green ribbon using average left/right wall offsets relative to `x_c(y)` (symmetrically clamped to **`[-10.0, -2.0] m` left** and **`[+2.0, +10.0] m` right**, default `±4.5 m`) + emerald edge rails |
| `/radar/sceneanalyzer` | `5 Hz` (stride `4`) | Non-overlapping PCA-oriented 3D cuboids + persistent IDs/metrics (`BUILDING` purple, `WALL` crimson, `HARD_GUARD` amber, `POLE_EXEMPT` gold, `ROAD_OBJECT` emerald for `>= 2.0 m²` / `>= 2.5 m`) |
| `/radar/custom_point_ownership` | `20 Hz` | `foxglove.PointCloud` (`28 B` stride) with `+Z up` (`z_sign=-1.0`) and `scene_zone` in byte `27` |

---

## 3. Verification & Benchmark (`session_20261209_172815`, `28,176` Frames)

- **Tests:** `20/20 OK` (`0.829 s`) in [`test_perception_core.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tests/test_perception_core.py), `3/3 OK` in [`test_characterization.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_characterization/tests/test_characterization.py), and Android `./gradlew testDebugUnitTest` (`BUILD SUCCESSFUL`).
- **MCAP Export:** [`session_20261209_172815_dual_tracker.mcap`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/reports/phase2_benchmarks/session_20261209_172815_dual_tracker.mcap) verified with `/radar/custom_tracks = 28,176`, `/radar/custom_point_ownership = 28,176`, `/radar/custom_occupancy_grid = 7,044`, `/radar/road_corridor = 7,044`, and `/radar/sceneanalyzer = 7,044`.
- **Scorecard ([`bench_20261209_172815.json`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/reports/phase2_benchmarks/bench_20261209_172815.json)):** Overall Recall `65.26%` (Onboard `61.23%`), Moving `67.78%` (`64.85%`), Stationary `50.91%` (`40.64%`), `40–70 m` **`53.91%`** (`38.05%`), Lon/Lat MAE `1.810 m / 0.742 m` (`1.839 m / 0.769 m`).
