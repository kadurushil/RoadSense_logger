# Plan #132C — Scene Classifier Refinement: Fixing `POLE_EXEMPT` Over-Triggering & Multi-Feature Structural Fingerprints

> **Parent Roadmap:** [`130_plan_radar_characterization_and_custom_perception_tracker.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/130_plan_radar_characterization_and_custom_perception_tracker.md)
> **Builds On:** [`132b_plan_occupancy_grid_road_corridor_and_structural_priors.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/132b_plan_occupancy_grid_road_corridor_and_structural_priors.md) (Phase 2B — Mutual-Exclusion & Persistent IDs)
> **Status:** **PROPOSED — AWAITING USER REVIEW & APPROVAL**

---

## 1. Goal Description

After verifying the Phase 2B non-overlapping `/radar/sceneanalyzer` overlay in Foxglove, two clear opportunities stand out to take structural perception from "good visual separation" to production-grade accuracy:

1. **Fix `POLE_EXEMPT` Over-Triggering:** Currently, too many ordinary road objects (parked car corner reflections, curbs, bumpers, road signs) are getting labeled `POLE_EXEMPT` because `bright_raw` in [`road_corridor.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/road_corridor.py) scans the entire `obstacle_cand_mask` instead of strictly rescuing isolated high-SNR metallic peaks *embedded inside `wall_mask`*, and ignores lower-SNR surrounding vehicle body cells.
2. **Teach the Classifier Richer Structural Signatures (Buildings vs. Walls vs. Road Boundaries vs. Poles vs. Vehicles):** Upgrade `SceneStructureAnalyzer` from 4 basic geometric thresholds to a **6-feature physics fingerprint** (geometry + solidity, behind-object ray-shadow/free-space check, SNR mean/peak/variance, road-tangent alignment, elevation Z-trust, and temporal persistence), backed by a **zero-manual-point-labeling calibration script** (`calibrate_scene_priors.py`) that learns exact Indian-road class boundaries from your existing Vision-synced logs and short scenario frame-ranges.

---

## 2. Root-Cause Diagnosis: Why Too Many Objects Look Like `POLE_EXEMPT`

In [`road_corridor.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/road_corridor.py#L223-L234):
```python
bright_raw = obstacle_cand_mask & (~bldg_mask) & (snr_mean >= 5.5) & (log_odds >= 5.0)
...
bright_pole_exempt = bright_raw & (b_cnt <= 2)
```
1. **Unscoped Mask (`obstacle_cand_mask` vs. `wall_mask`):** Every isolated bright cell on a parked car, auto-rickshaw, or road shoulder has `snr_mean >= 5.5 dB` and `b_cnt <= 2`, so it gets pulled into `bright_pole_exempt` even when it was **never part of a wall**!
2. **Ignores Neighboring Lower-SNR Body Cells:** A parked car has 1–2 bright specular corner cells (`+6 dB`) attached to 6–12 moderate-SNR body cells (`+1..+4 dB`). Checking only `bright_raw` neighbors blinds the detector to the attached car body.
3. **No Local Contrast Requirement:** A real metallic light pole (`Onboard ID 7082`, `29–33 dB` = `+7..+12 dB` excess SNR) stands out sharply (`>= +3.5 dB` brighter) above its adjacent concrete curb/guardrail cells, with low SNR variance (`snr_var < 6.0 dB²`).

---

## 3. User Review Required

> [!IMPORTANT]
> **Key Design Decision — Scope of `POLE_EXEMPT`:**
> Should `POLE_EXEMPT` be restricted **strictly** to compact, isolated metallic peaks (`<= 1.0 m × 1.0 m`, `excess_snr >= +6.5 dB`, `snr_var < 6.5 dB²`, **no attached multi-cell vehicle body**) that are being rescued from a `wall_mask` median/curb (like `ID 7082`), while ordinary compact objects in the road stay `ROAD_OBJECT` / `HARD_GUARD`? (Recommended: **Yes** — eliminates 90%+ of false `POLE_EXEMPT` labels immediately.)

> [!TIP]
> **How You Can "Feed" Examples of Buildings, Walls & Road Boundaries Without Point-by-Point Labeling:**
> You do **not** need to hand-label individual radar points. You only need to list a handful of short **frame windows** in a small YAML/JSON manifest (e.g., `building_corner: [1200..1300]`, `stone_wall_left: [5800..5950]`, `narrow_alley: [3140..3840]`, `light_pole_7082: [8875..8925]`, `open_highway: [17300..17600]`). Our offline calibration script will automatically extract the 6-feature physics distributions for every grid cluster in those scenes (cross-referenced with Vision vehicle boxes) and write an updated `scene_structure_profile.json`!

---

## 4. Open Questions

1. **Scenario Manifest:** Would you like to provide 4–6 short Foxglove frame ranges from `session_20261209_172815` (e.g., clear building corner, straight wall, tree-lined curb, light pole) so `calibrate_scene_priors.py` calibrates directly on your exact reference scenes?
2. **Boundary-Zone Static Box Suppression (`In-FOV Unmatched All`):** Once `WALL` and `BUILDING` classification is tightened by the 6-feature fingerprint, should we also suppress small `1–3` cell stray fragments sitting directly inside `ZONE_ROAD_BOUNDARY` (outside the `2.2 m` Hard Inner Gate) from spawning amber `S*` static tracks?

---

## 5. Proposed Changes

### Component 1: Surgical `POLE_EXEMPT` Fix & 6-Feature Structural Fingerprint

#### [MODIFY] [`road_corridor.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/road_corridor.py)
1. **Strict `POLE_EXEMPT` Rescue Rule:**
   - Restrict `bright_raw` strictly to cells **inside `wall_mask`** (never steal cells from `road_obj_mask` parked cars!).
   - Require `snr_mean >= 6.5` (raw `~28–34 dB`), `log_odds >= 5.2`, `snr_var < 6.5` (solid metal, not fluctuating leaves), longitudinal compactness `b_cnt <= 2` (`±1.5 m`), AND local SNR contrast `snr_mean - local_wall_snr_mean >= 3.0 dB` (sharp metallic spike protruding above the concrete wall).
2. **6-Feature Component Fingerprint (`_compute_structure_features`):**
   Compute for every `>= 4`-cell component:
   - **Geometry & Solidity:** `L_maj`, `L_min`, `area_m2`, `eig_ratio`, `solidity = area_m2 / max(L_maj * L_min, 0.25)` (L-shaped building corners have low solidity `0.30–0.65` with large `L_maj × L_min`; compact trucks/cars have higher solidity and `L_min <= 2.8 m`).
   - **Behind-Object Free-Space Shadow (`behind_free_frac`):** Sample the `1.5–3.5 m` band radially *behind* the cluster away from ego in `log_odds`: solid buildings/retaining walls show **zero free-space carving** (`behind_free_frac < 0.15`), whereas narrow road signs, poles, and isolated vehicles allow rays past them.
   - **Road-Tangent Alignment (`delta_road_angle_deg`):** Angle difference between component PCA major axis and local road tangent `atan2(1.0, -kappa * y)`: continuous walls align within `<= 25°`, whereas building front facades / L-corners bend `45°–90°`.
   - **SNR & Z Profile:** `mean_ex_snr`, `p90_ex_snr`, `mean_snr_var`, and `z_up_mean` (for `R <= 15 m` where `z_w_sum >= 1.0`).
   - **Temporal Persistence:** `mean_hits` across cells (walls/buildings build high cumulative hits; transient reflections stay low).
3. **Structured Scoring / Decision Table (Profile-Driven):**
   - Load thresholds from `SceneStructureProfile` (defaults in `profile.py`, overridable via `scene_structure_profile.json`) so future tuning or ML replacement requires zero code rewrites.
   - Pass `snr_var` and `z_mean` into `SceneStructureAnalyzer.analyze(...)` from `occupancy_grid.py`.

---

### Component 2: Zero-Manual-Point-Labeling Calibration Script

#### [NEW] `tools/radar_perception_core/calibrate_scene_priors.py`
- Reads `session_20261209_172815` (plus optional scenario frame-range JSON manifest) and Vision tracks.
- Extracts the exact 6-feature vectors for:
  - Vision-matched `PARKED_CAR` / `PARKED_TRUCK`
  - User-tagged or outer-corridor `BUILDING` / `WALL` / `POLE` / `TREE_CURB` windows
- Prints a clean separability summary table (P10/P50/P90 per feature per class) and exports `reports/phase2_benchmarks/scene_structure_profile.json`.

---

### Component 3: Optional Boundary-Zone Fragment Cleanup

#### [MODIFY] [`occupancy_grid.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/occupancy_grid.py)
- Pass `self.snr_var` into `self.structure_analyzer.analyze(...)`.
- If approved in Open Question #2: suppress weak `1–2` cell isolated specks inside `ZONE_ROAD_BOUNDARY` (strictly outside the `2.2 m` Hard Inner Safety Gate) from spawning amber `S*` static tracks, cutting `In-FOV Unmatched All (%)` while preserving all road-corridor parked vehicles and poles.

---

## 6. Verification Plan

### Automated Tests
Add 3 new regression tests to [`test_perception_core.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tests/test_perception_core.py):
1. `test_parked_car_bright_corner_not_mislabeled_as_pole_exempt`: A bright `+8 dB` parked car inside the road corridor MUST classify as `ROAD_OBJECT` / `HARD_GUARD`—NEVER `POLE_EXEMPT`.
2. `test_isolated_bright_pole_on_guardrail_rescued_as_pole_exempt`: A `+9 dB` metallic pole embedded in a `+1 dB` guardrail band (`ID 7082`) is rescued as `POLE_EXEMPT` and tracked as `STATIC_OBSTACLE`.
3. `test_l_corner_building_low_solidity_and_ray_shadow`: Distinguishes an L-shaped building corner (`solidity < 0.65`, zero free space behind) from a narrow shoulder vehicle (`solidity > 0.70`, free space behind).
- Run:
  ```powershell
  conda run -n roadsense-mcap python -m unittest discover -s tools/radar_perception_core/tests -v
  ```

### Manual Foxglove Verification
- Run `replay_benchmark.py` with `--export-mcap` and verify on `/radar/sceneanalyzer` across `1248`, `2675`, `5864`, `8896–8924` (`ID 7082`), and `17300–18150` that:
  - False `POLE_EXEMPT` yellow pillars on parked cars/curbs are gone.
  - Real metallic poles (`ID 7082`), stone walls (`W1, W2`), and buildings (`B1, B2`) separate cleanly with zero overlap.
