# Plan #132B — Occupancy-Grid Road Corridor & Structural Scene Priors (Walls, Buildings & Free-Space)

> **Parent Roadmap:** [`130_plan_radar_characterization_and_custom_perception_tracker.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/130_plan_radar_characterization_and_custom_perception_tracker.md)
> **Builds On:** [`132_plan_phase2_standalone_dual_path_radar_tracker.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/132_plan_phase2_standalone_dual_path_radar_tracker.md) (Phase 2 v4)
> **Feeds Into:** Phase 3 Real-Time Kotlin Port (`#133`) & Part 2 ML Auto-Labeler
> **Status:** **PROPOSED — AWAITING USER REVIEW & APPROVAL**

---

## 1. Goal Description & Feasibility Verdict

**Yes — this idea will work extremely well, and it is a proven production ADAS architecture** (used in automotive radar **Free-Space Estimation** and **Static Environment Mapping**).

Look at what your two Foxglove captures already demonstrate on our existing `0.5 m` [`StaticOccupancyGrid`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/occupancy_grid.py#L64-L588):

![Curved/L-shaped building corner and open center road corridor visible in the 0.5m occupancy grid](C:/Users/rakadu1.AHEAD/.gemini/antigravity/brain/979d3c43-24d3-4231-a989-4ab1580a8f44/.user_uploaded/media_1797326283759_875bbed3.png)

![Long left stone wall + guardrail forming a crisp BEV boundary while onboard TLV 3 still places a false yellow FCW box on the wall](C:/Users/rakadu1.AHEAD/.gemini/antigravity/brain/979d3c43-24d3-4231-a989-4ab1580a8f44/.user_uploaded/media_1797326299558_126fa652.jpg)

### Why the Classic Tracker Misses This & What We Gain
1. **Current limitation:** [`StaticOccupancyGrid`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/occupancy_grid.py#L288-L317) currently detects walls only by counting cells in **straight vertical columns** (`ix - 1 .. ix + 1`, `span_y >= 6.5 m`). The moment a road curves, or a tall building forms an **angled facade or L-shaped corner** (Image 1, right side), the column heuristic misses it—allowing wall corners to fragment into false static object boxes (`S...`) and allowing multipath mirror ghosts behind the wall to spawn dynamic tracks.
2. **Proposed upgrade:** Rather than replacing GTRACK with a heavy particle-filter DOGMa (which would hurt velocity accuracy and mobile CPU budget), we **upgrade our lightweight `0.5 m` occupancy grid into a real-time Structural Scene Prior** that segments the BEV map every frame into:
   - **`ZONE_DRIVABLE_ROAD`** — the open free-space corridor ahead of ego (curved by live ego yaw rate).
   - **`ZONE_ROAD_BOUNDARY`** — detected continuous walls, guardrails, and building facades/corners.
   - **`ZONE_BEYOND_STRUCTURE`** — space physically *behind* a confirmed solid wall or building (where real road vehicles cannot exist—only radar bleed-through and mirror multipath).
3. **Closed-loop payoff:** Feeding this structural map back into Stage 1 (`PointPhysicsPreprocessor`) and Stage 2B (`GtrackDynamicTracker`) lets the tracker apply **full sensitivity inside the drivable road**, **strict facade-rejection on walls/buildings**, and **zero false FCW births behind solid structures**—all in `< 1.0 ms` Python / `< 0.3 ms` Kotlin.

---

## 2. End-to-End Architecture

```mermaid
flowchart TD
    A["Stage 0: EgoMotionEstimator<br/>(v_ego, yaw_rate -> road curvature k)"] --> B["Stage 2A: StaticOccupancyGrid<br/>(120x160 @ 0.5m, log_odds + SNR + Z)"]
    B --> C["NEW Stage 2A-2: SceneStructureAnalyzer<br/>1. Curved Centerline + Polar Free-Space Ray-Cast<br/>2. Left/Right Road Corridor x_left(y), x_right(y)<br/>3. 2D PCA / Shape Classifier: WALL vs BUILDING vs OBSTACLE"]
    C --> D["ScenePriorMap (3 Zones + Structure Polylines)<br/>ZONE_DRIVABLE_ROAD | ZONE_ROAD_BOUNDARY | ZONE_BEYOND_STRUCTURE"]
    D -->|"Next-frame feedback (1-frame lag = 50ms)"| E["Stage 1: PointPhysicsPreprocessor<br/>Tag behind-wall ghosts & raise facade breakout"]
    D -->|"Same-frame feedback"| F["Stage 2A CCL Static Objects<br/>Only promote road-corridor obstacles (ignore walls/buildings)"]
    D -->|"Same-frame feedback"| G["Stage 2B: GtrackDynamicTracker<br/>Zone-aware birth, confirmation & class_hint"]
    D --> H["Foxglove Visualization<br/>/radar/road_corridor (Green Road + Purple Walls/Buildings)"]
```

---

## 3. User Review Required

> [!IMPORTANT]
> **Key Design Decision 1 — Protecting Parked Trucks / Buses on the Road Shoulder (Image 2, Right Side):**
> A `10 m` parked truck on the shoulder looks long in BEV, just like a wall. To ensure we **never** misclassify a parked truck/bus as a `WALL` or `BUILDING`:
> - **Ego-Lane Hard Guard:** Anything encroaching within `|x - x_center(y)| <= 2.2 m` of the ego path is **never** suppressed as a wall/building—it always remains a `STATIC_OBSTACLE`.
> - **Finite Shoulder Vehicle vs. Architecture:** Only structures that either (a) span `>= 10.0 m` continuously along the road edge, (b) have deep off-road footprint (`area >= 12 m²` extending `>= 2.5 m` laterally away from the road), or (c) sit *outside* the inner lane edge (`|x - x_center(y)| >= 2.8 m`) are tagged `CLUTTER_WALL` / `CLUTTER_BUILDING`.

> [!WARNING]
> **Key Design Decision 2 — Intersections & Side-Alley Emergence Safety:**
> `ZONE_BEYOND_STRUCTURE` is computed **strictly row-by-row / ray-by-ray behind actual occupied wall/building cells**—it is **never** extrapolated forward across open gaps. The moment a building corner ends at an intersection or side alley, the free-space ray shoots into the opening and immediately marks that side street as `ZONE_DRIVABLE_ROAD`, so emerging motorcycles or pedestrians are tracked with zero delay.

---

## 4. Open Questions

1. **Visualization Style in Foxglove:** Would you like `/radar/road_corridor` rendered as (a) a **translucent green drivable-road ribbon + red/purple wall & building boundary polylines** (Recommended, cleanest over the occupancy grid), or (b) distinct `class_id` colors inside `/radar/custom_occupancy_grid` itself (e.g., `CLUTTER_BUILDING = 6`, `ZONE_ROAD = 7`), or **both**?
2. **Workspace Mirroring & Ordering:** Should we implement this as **Phase 2B** right after committing the Phase 2 baseline (so Phase 3 Kotlin port `#133` includes it from Day 1), or keep Phase 3 Kotlin port strictly on Phase 2 v4 first and add Phase 2B later?

---

## 5. Proposed Changes

### Component 1: Data Contracts & New Semantic Classes

#### [MODIFY] [`data_models.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/data_models.py)
- Add new semantic clutter & zone constants (1:1 Kotlin `Int` constants):
  ```python
  # Additional structural clutter classes
  CLUTTER_BUILDING = 6      # Large architectural corner / multi-cell building footprint

  # BEV Scene Zone IDs (per-cell & per-point)
  ZONE_DRIVABLE_ROAD = 0    # Open free-space corridor ahead of ego
  ZONE_ROAD_BOUNDARY = 1    # On a confirmed wall / guardrail / building facade
  ZONE_BEYOND_STRUCTURE = 2 # Physically behind a solid wall/building (multipath shadow)
  ```
- Add `@dataclass class RoadCorridorState`:
  - `y_bins_m: np.ndarray` (`float32 (60,)`, `y = 1.0..60.0 m` @ `1.0 m` step)
  - `x_center_m: np.ndarray` (curvature-predicted ego road centerline)
  - `x_left_wall_m: np.ndarray` / `x_right_wall_m: np.ndarray` (`NaN` where open/intersection)
  - `left_solid_mask: np.ndarray` / `right_solid_mask: np.ndarray` (`bool (60,)`, true only where backed by confirmed `WALL`/`BUILDING`/`GUARDRAIL`)
  - `zone_grid: np.ndarray` (`uint8 (160, 120)` matching `StaticOccupancyGrid` cells)
  - `structure_polylines: List[Tuple[str, List[Tuple[float, float]]]]` (for Foxglove `/radar/road_corridor`)
- Attach `road_corridor: RoadCorridorState | None = None` to `PerceptionFrameResult` and `scene_zone: np.ndarray` (`uint8 (N,)`) to `PointAnnotations`.

---

### Component 2: Curved Free-Space Corridor & 2D Structural Classifier

#### [NEW] `tools/radar_perception_core/road_corridor.py`
A dedicated, zero-SciPy, flat-array module (`SceneStructureAnalyzer`) invoked directly after `StaticOccupancyGrid` updates `log_odds` and `hits`:

1. **2D Connected-Component Structural Classification (Replaces Rigid Vertical-Only Wall Heuristic):**
   - Run gap-bridging CCL (`±2` cells = `±1.0 m` in **both X and Y**, isotropic so curved/angled walls and L-shaped building corners stay connected as one structure!).
   - For each static component with `n_cells >= 4`, compute fast closed-form 2D covariance eigenvalues `λ1 >= λ2` (`2×2` analytic formula—no `np.linalg.eig` needed), major/minor spans `(L_maj, L_min)`, occupied area `A = n_cells * 0.25 m²`, and minimum lateral clearance to the ego centerline `d_center`:
     - **`CLUTTER_BUILDING`:** `d_center >= 2.4 m` AND (`A >= 12.0 m²` OR (`L_maj >= 5.5 m` AND `L_min >= 2.8 m` — catches L-corners like Image 1!)).
     - **`CLUTTER_GUARDRAIL` / Wall Facade:** `d_center >= 2.2 m` AND `L_maj >= 6.0 m` AND (`λ1 / max(λ2, 0.05) >= 5.5` — catches straight, angled, and gently curved walls like Image 2!).
     - **Compact Bright Pole Exemption:** Preserves isolated `snr_mean >= +5.5 dB` metallic poles only when they are *not* embedded inside a `>= 12 m²` building interior.
2. **Curved Centerline & Lateral Free-Space Ray-Cast:**
   - Compute smoothed road curvature $\kappa = \text{clip}(\omega_{\text{yaw}} / \max(v_{\text{ego}}, 2.5), -0.05, +0.05)\text{ m}^{-1}$ (low-pass filtered `alpha = 0.15` so steering jitter doesn't whip the corridor).
   - For each `1.0 m` longitudinal bin `y ∈ [1, 60] m`:
     - `x_c = -0.5 * κ * y²` (Radar ISO `+X` right, `+yaw` CCW left turn bends road left `-X`).
     - Scan outward cell-by-cell from `x_c` toward `-30 m` (left) and `+30 m` (right) until hitting the first mature structural cell (`WALL` / `BUILDING` / `GUARDRAIL`, or `log_odds >= 2.8 & hits >= 3.0`).
     - Temporally smooth `x_left_wall_m(y)` and `x_right_wall_m(y)` with asymmetric EMA (fast inward expansion on new walls, gentle outward relaxation at intersections) and clamp corridor width to `[3.2 m, 24.0 m]`.
3. **Zone Grid Generation (`zone_grid (160, 120)`):**
   - For each row `iy` (mapped to `y_bin`):
     - Cells strictly inside `[x_left + 1.0 m, x_right - 1.0 m]` → `ZONE_DRIVABLE_ROAD`.
     - Cells within `±1.2 m` of a detected solid wall/building boundary → `ZONE_ROAD_BOUNDARY`.
     - Cells strictly outside `[x_left - 1.2 m, x_right + 1.2 m]` **where `left_solid_mask[y_bin]` / `right_solid_mask[y_bin]` is True** → `ZONE_BEYOND_STRUCTURE`.
     - Where no solid wall exists (open intersection / side street) → `ZONE_DRIVABLE_ROAD`.

---

### Component 3: Closed-Loop Integration into Preprocessor, Grid & GTRACK

#### [MODIFY] [`occupancy_grid.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/occupancy_grid.py)
- Delegate Step 4B (wall/building separation) to `SceneStructureAnalyzer`, marking building cells as `CLUTTER_BUILDING` and wall/curb facades as `CLUTTER_GUARDRAIL`.
- Restrict `_StaticTrackSlot` promotion strictly to `CLUTTER_OBJECT` components inside `ZONE_DRIVABLE_ROAD` (or encroaching inward from `ZONE_ROAD_BOUNDARY` toward the ego lane)—stopping wall fragments and building corners from spawning amber static boxes.

#### [MODIFY] [`physics_preprocessor.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/physics_preprocessor.py)
- Accept previous frame's `zone_grid` (warped into current sensor frame, `50 ms` freshness) and populate `annotations.scene_zone`.
- **Behind-Wall Multipath Suppression:** Any dynamic point in `ZONE_BEYOND_STRUCTURE` (`>= 1.2 m` behind a confirmed solid wall/building) is tagged `MULTIPATH_MIRROR_WALL` (`CLUTTER_MULTIPATH`), preventing radar bleed-through and wall reflections from ever reaching dynamic DBSCAN.
- **Facade Breakout Guard:** Points in `ZONE_ROAD_BOUNDARY` require `|world_vr| >= 2.2 m/s` (instead of `0.8 m/s`) to be classified `MOTION_DYNAMIC`, cutting wall-edge Doppler leakage at the source.

#### [MODIFY] [`gtrack_dynamic_tracker.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/gtrack_dynamic_tracker.py)
- **Zone-Aware Birth & Confirmation:**
  - Block new dynamic track births (`polar_dbscan_2d`) whose centroid lies in `ZONE_BEYOND_STRUCTURE`.
  - For births on `ZONE_ROAD_BOUNDARY`, require `hits >= 6` and inward/road-aligned displacement before `TRACK_STATE_CONFIRMED` (while `ZONE_DRIVABLE_ROAD` retains fast `3–4` hit confirmation).
- **Enriched `class_hint`:** Tracks use scene context so road-corridor vehicles/VRUs are never confused with static signage/architecture.

#### [MODIFY] [`engine.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/engine.py) & [`replay_benchmark.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/replay_benchmark.py)
- Wire `SceneStructureAnalyzer` into `RadarPerceptionEngine.process_frame`.
- Add `/radar/road_corridor` (`foxglove.SceneUpdate`) to `export_dual_tracker_mcap` showing the live green free-space road ribbon + red/purple detected walls & building corners, and add `scene_zone` as a field in `/radar/custom_point_ownership`.

---

## 6. Verification Plan

### Automated Tests
1. **Unit & Regression Tests** (add 4 new tests to [`test_perception_core.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tests/test_perception_core.py)):
   - `test_curved_wall_and_l_corner_building_classified_not_boxed`: Synthetic L-shaped corner building (mirroring Image 1) + angled wall classified as `CLUTTER_BUILDING` / `CLUTTER_GUARDRAIL` with zero false static object boxes.
   - `test_behind_wall_mirror_ghost_blocked_by_zone_prior`: Dynamic multipath ghost `2.5 m` behind a confirmed solid wall is tagged `ZONE_BEYOND_STRUCTURE` / `MULTIPATH_MIRROR_WALL` and never spawns a track.
   - `test_intersection_gap_allows_side_alley_motorcycle_immediately`: Wall ends at `y = 20 m`; motorcycle emerging from `x = +5 m, y = 24 m` sees `ZONE_DRIVABLE_ROAD` and confirms with zero extra latency.
   - `test_parked_truck_on_shoulder_preserved_as_obstacle`: A `9 m` parked truck encroaching into `x = +2.0 m` (mirroring Image 2 right side) stays `CLUTTER_OBJECT` / `STATIC_OBSTACLE` and is NOT misclassified as a wall.
   - Command:
     ```powershell
     conda run -n roadsense-mcap python -m unittest discover -s tools/radar_perception_core/tests -v
     ```

### Benchmark & Manual Foxglove Verification
1. Re-run the full `28,176`-frame benchmark on `session_20261209_172815` (`replay_benchmark.py`) and compare against Phase 2 v4 (`Overall Recall 65.97%`, `In-FOV Unmatched All 75.60%`, `Dyn Unmatched 60.09%`, `P50/P95 latency`):
   - **Target:** Cut `In-FOV Unmatched All (%)` by `>= 10 pp` (removing roadside wall/building boxes) while keeping `Vision Recall Overall >= 65%` and Python latency `P95 < 12 ms`.
2. **Manual Foxglove Inspection:** Open the regenerated MCAP on the exact two scenes you shared (including `video_frame_index 5864` from Image 2 and the narrow alley `3141–3840`) and verify:
   - The green `/radar/road_corridor` ribbon cleanly hugs the drivable road between the left stone wall and right building/truck.
   - Zero amber static boxes or cyan dynamic ghosts appear on the left stone wall or inside the right-hand building corner, while the right-side truck and ahead traffic remain cleanly boxed.
