# Walkthrough #132C (Part 1) — Deterministic `POLE_EXEMPT` Refinement

> **Plan:** [`132c_plan_scene_classifier_pole_refinement_and_structural_fingerprints.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/132c_plan_scene_classifier_pole_refinement_and_structural_fingerprints.md)
> **Scope Executed:** **Point 1 only (`POLE_EXEMPT` deterministic refinement)**; Point 2 (`calibrate_scene_priors.py` + 6-feature structural calibration) deferred until additional scenario frame ranges are captured.

---

## 1. Root Causes Eliminated

Previously, `bright_raw` in [`road_corridor.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/road_corridor.py) scanned the entire `obstacle_cand_mask`, causing bright specular corners on parked cars, uniformly bright walls/endpoints, and attached roadside objects to receive `POLE_EXEMPT`.

---

## 2. Deterministic Filters Implemented

In [`road_corridor.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/road_corridor.py#L233-L290) and [`occupancy_grid.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/occupancy_grid.py#L303-L312):

1. **Strict `wall_mask & (~bldg_mask)` Scoping:** Only rescues poles embedded in a continuous wall/guardrail band—never relabels standalone road vehicles.
2. **Steady Metallic Peak Thresholds:** Requires `snr_mean >= 6.8 dB`, `log_odds >= 5.2`, and `snr_var < 45.0 dB²` (calibrated directly from `ID 7082`, which hit `snr_mean = +8.3 dB` and `snr_var = 35.6 dB²` at `11.4 m/s`, whereas overly tight `6.5 dB²` dropped moving metallic poles).
3. **2D Compactness (`<= 1.0 m × 1.0 m`):** Enforces `y_cnt <= 2` (`±1.5 m`) AND `x_cnt <= 2` (`±1.0 m`).
4. **Attached Road-Body Veto:** Rejects candidates with `>= 3` adjacent `non_wall_cand` cells in their `±1.5 m` neighborhood (blocks parked car corners touching curbs).
5. **Local Wall Contrast (`>= 4.0 dB`):** Requires dimmer non-pole neighbor wall cells (`nbr_wall`) within `±2.5 m` and `snr_mean - mean(nbr_wall) >= 4.0 dB`, preventing uniformly bright stone walls and their endpoints from sparking false poles.

---

## 3. Verification Results

- **Unit & Regression Tests:** `22/22 OK` (`0.899 s`) in [`test_perception_core.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tests/test_perception_core.py) (including `test_parked_car_bright_corner_not_mislabeled_as_pole_exempt` and `test_bright_stone_wall_not_fragmented_into_pole_exempt`) + `3/3 OK` (`1.216 s`) in `tools/radar_characterization/tests`.
- **Real Session Spot-Check (`session_20261209_172815`):**
  - `pole7082_8870-8925`: Light pole `ID 7082` recovered (`18` tracked static hits from `(-3.25, 14.08)` down to `(-3.30, 0.83)`).
  - False `POLE_EXEMPT` detections cut cleanly in half on `corner_17700-18000` (`489 -> 231`) and `f1200-1300` (`241 -> 148`) with zero impact on `WALL`/`BUILDING`/`HARD_GUARD` classification.
