# Plan #137: Custom Radar Tracker Readability, Centralized Tuning & Modular Refactor

## Goal Description

The Python Custom Radar Perception Core (`tools/radar_perception_core/`) currently lives as a flat directory of large monolithic files (`gtrack_dynamic_tracker.py` at 1,014 lines, `road_corridor.py` at 1,008 lines, `occupancy_grid.py` at 665 lines, `track_promoter.py` at 391 lines, `physics_preprocessor.py` at 333 lines, `ego_motion.py` at 324 lines). Over **180 tuning constants, thresholds, EMA alphas, noise sigmas, and lifecycle gates** are scattered inline across these files, making it tedious to inspect algorithmic logic or make quick tuning adjustments manually.

This plan refactors `tools/radar_perception_core/` (Phase 1 — Python) with **zero behavioral changes** (100% numerical parity verified against all 35 existing unit & C++ native parity tests) to achieve two primary goals:

1. **Single-File Centralized Tuning (`tuning.py`)**: Every tunable parameter, threshold, gate, weight, EMA alpha, and noise sigma lives in one clean, stage-grouped configuration file (`tools/radar_perception_core/tuning.py`).
2. **Modular Block-per-File Architecture (1:1 C++ Parity)**: Every major algorithmic block (Doppler RANSAC, Ego Motion, Multipath Tagger, Physics Preprocessor, Occupancy Grid, Static CCL Tracker, Connected Components/PCA, Structure Classifier, Road Corridor/Free-Space, Track Promoter, Polar DBSCAN, IMM-EKF, Static Arbitration, GTRACK Manager) lives in its own focused, readable file (~90–350 lines each) inside a directory tree that mirrors `app/src/main/cpp/radar_perception_core/src/` 1:1.

> [!NOTE]
> **Phase 2 (C++ Mirroring — Deferred until Python Approval & Verification):** Once the Python refactor is complete and verified, we will mirror `tuning.py` into `app/src/main/cpp/radar_perception_core/include/tuning_params.hpp` (and align any remaining C++ file splits like `static_tracker.cpp` / `static_arbitration.cpp`) so both codebases share identical structure and parameter names.

---

## User Review Required

> [!IMPORTANT]
> **Decision 1 — Removing Old Flat Monolith Files vs. Compatibility Shims:**
> A repo-wide import audit confirmed that external callers (`convert_session_to_mcap.py`, `roadsense_web_server.py`, `replay_benchmark.py`, `calibrate_scene_priors.py`, `test_native_parity.py`) ONLY import `engine`, `native_engine`, `profile`, `data_models`, and `mcap_writers` — all of which stay at the package root. Only 2 internal unit test files (`test_perception_core.py`, `test_track_promoter.py`) import `ego_motion`, `physics_preprocessor`, or `track_promoter` directly.
> - **Recommended (Option A):** Delete the old flat monolith files (`ego_motion.py`, `physics_preprocessor.py`, `occupancy_grid.py`, `road_corridor.py`, `polar_dbscan.py`, `gtrack_dynamic_tracker.py`, `track_promoter.py`) after moving them into their subpackages, update the 2 test files' imports, and re-export all public classes in `__init__.py`. This keeps the directory crystal-clear with zero duplicate filenames when navigating manually.
> - **Alternative (Option B):** Leave thin 5-line re-export shims at the old flat paths (creates duplicate filenames in IDE search/tree).

> [!WARNING]
> **Decision 2 — JSON Profile Override Precedence (`radar_sensor_profile.json` & `scene_structure_profile.json`):**
> Currently, `RadarSensorProfile.load_default()` and `SceneStructureProfile.load_default()` automatically load JSON files from `reports/phase1_day0_baseline/radar_sensor_profile.json` and `reports/phase2_benchmarks/scene_structure_profile.json` if present on disk.
> - If you edit a sensor/scene parameter in `tuning.py`, those JSON files would silently override it unless we make the precedence explicit.
> - **Proposed Design:** `tuning.py` will hold **all algorithm tuning parameters** (100% authoritative in `tuning.py`, never overridden by JSON) AND a clearly documented `use_json_profiles: bool = True` flag (plus default values imported by `profile.py`). Flipping `use_json_profiles = False` in `tuning.py` lets you override *even* the JSON-backed sensor/scene thresholds directly from `tuning.py` during rapid tuning experiments.

## Open Questions

1. Do you prefer **Option A (clean subpackages, no duplicate shim files)** or **Option B (keep flat re-export shims)**?
2. Should `replay_benchmark.py` (1,193 lines — offline replay, metrics & Foxglove benchmark runner) stay untouched in this pass so we focus purely on the core tracker algorithm, or do you want it split later as a follow-up?

---

## Architecture Overview & 1:1 Python ↔ C++ Mapping

```mermaid
flowchart TD
    TUN["tuning.py<br/>Single Source of Truth for ALL Parameters"]

    subgraph Root["tools/radar_perception_core/ (Public Facade)"]
        ENG["engine.py (~170 L)<br/>RadarPerceptionEngine"]
        DM["data_models.py (~219 L)"]
        PROF["profile.py (~260 L)"]
    end

    subgraph S0["ego/ (Stage 0)"]
        RANSAC["doppler_ransac.py (~100 L)"]
        EGO["ego_motion.py (~210 L)"]
    end

    subgraph S1["physics/ (Stage 1)"]
        PHYS["physics_preprocessor.py (~180 L)"]
        MP["multipath_tagger.py (~170 L)"]
    end

    subgraph S2A["grid/ (Stage 2A)"]
        OCC["occupancy_grid.py (~270 L)"]
        STAT["static_tracker.py (~260 L)"]
    end

    subgraph S2C["scene/ (Stage 2A-2, 2C, 2D)"]
        CCL["connected_components.py (~120 L)"]
        CLS["structure_classifier.py (~320 L)"]
        CORR["road_corridor.py (~340 L)"]
        PROM["track_promoter.py (~320 L)"]
    end

    subgraph S2B["tracking/ (Stage 2B)"]
        DB["polar_dbscan.py (~100 L)"]
        IMM["imm_ekf.py (~220 L)"]
        ARB["static_arbitration.py (~140 L)"]
        GTR["gtrack_manager.py (~360 L)"]
    end

    TUN -.-> ENG
    TUN -.-> S0 & S1 & S2A & S2C & S2B
    ENG --> EGO --> RANSAC
    ENG --> PHYS --> MP
    ENG --> OCC --> STAT
    OCC --> CORR --> CLS --> CCL
    ENG --> GTR --> IMM & DB & ARB
    ENG --> PROM
```

### Exact 1:1 Mapping to C++ (`app/src/main/cpp/radar_perception_core/`)

| Pipeline Stage | Python Module (New) | C++ Mirror (Existing / Phase 2) | Target Lines |
| :--- | :--- | :--- | :---: |
| **Central Tuning** | `tuning.py` | `include/tuning_params.hpp` *(Phase 2)* | ~380 |
| **Orchestrator** | `engine.py` | `src/engine.cpp` | ~170 |
| **Stage 0: Ego** | `ego/doppler_ransac.py` | `src/ego/doppler_ransac.cpp` | ~100 |
| **Stage 0: Ego** | `ego/ego_motion.py` | `src/ego/ego_motion.cpp` | ~210 |
| **Stage 1: Physics** | `physics/physics_preprocessor.py` | `src/physics/physics_preprocessor.cpp` | ~180 |
| **Stage 1: Physics** | `physics/multipath_tagger.py` | `src/physics/multipath_tagger.cpp` | ~170 |
| **Stage 2A: Grid** | `grid/occupancy_grid.py` | `src/grid/occupancy_grid.cpp` | ~270 |
| **Stage 2A: Static** | `grid/static_tracker.py` | `src/grid/static_tracker.cpp` *(Phase 2 split)* | ~260 |
| **Stage 2A-2: CCL/PCA** | `scene/connected_components.py` | `src/scene/connected_components.cpp` | ~120 |
| **Stage 2A-2: Classifier** | `scene/structure_classifier.py` | `src/scene/structure_classifier.cpp` | ~320 |
| **Stage 2C: Corridor** | `scene/road_corridor.py` | `src/scene/road_corridor.cpp` | ~340 |
| **Stage 2D: Promoter** | `scene/track_promoter.py` | `src/scene/track_promoter.cpp` | ~320 |
| **Stage 2B: DBSCAN** | `tracking/polar_dbscan.py` | `src/tracking/polar_dbscan.cpp` | ~100 |
| **Stage 2B: IMM-EKF** | `tracking/imm_ekf.py` | `src/tracking/imm_ekf.cpp` | ~220 |
| **Stage 2B: Arbitration** | `tracking/static_arbitration.py` | `src/tracking/static_arbitration.cpp` *(Phase 2 split)* | ~140 |
| **Stage 2B: GTRACK** | `tracking/gtrack_manager.py` | `src/tracking/gtrack_manager.cpp` | ~360 |

Every single core algorithmic file will be **~100 to ~360 lines** — small enough to read end-to-end in a few minutes!

---

## Proposed Changes

### 1. Centralized Tuning File (Single Source of Truth)

#### [NEW] [tuning.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tuning.py)

Contains one top-level `TrackerTuning` dataclass composing 9 clean, self-documented stage dataclasses, plus a module-level `DEFAULT_TUNING = TrackerTuning()` singleton. Every field has inline units and a 1-line explanation of what happens when you raise/lower it.

```python
@dataclass
class EgoMotionTuning:
    # Doppler RANSAC
    ransac_inlier_thresh_mps: float = 0.55
    ransac_min_range_m: float = 1.5
    ransac_max_range_m: float = 80.0
    ransac_lat_reg: float = 2.0
    ransac_lon_reg: float = 0.02
    # Watchdogs & Fusion
    can_spd_stuck_diff_mps: float = 0.85
    can_spd_stuck_streak: int = 10
    can_yaw_stuck_streak: int = 8
    ransac_blend_wheel_weight: float = 0.55
    ransac_blend_tlv5_weight: float = 0.70
    # EMA & Deadbands
    alpha_v_can: float = 0.88
    alpha_v_radar: float = 0.45
    alpha_w_can: float = 0.65
    alpha_w_phone: float = 0.20
    yaw_deadband_phone_radps: float = 0.035
    yaw_deadband_can_radps: float = 0.012
    # ZUPT Standstill Hysteresis
    zupt_stop_streak: int = 3
    zupt_move_streak: int = 2
    ...

@dataclass
class PhysicsTuning: ...       # Motion gates, static/facade prior demotes, cluster veto, BPM & multipath thresholds
@dataclass
class OccupancyGridTuning: ... # Grid bounds (X/Y/CELL_SIZE), decay, ray carving, hit log-odds, semantic masks, static CCL, VRU promotion
@dataclass
class SceneAnalyzerTuning: ... # Curvature EMA, CCL radii, wall NMS, pole rescue, corridor ray-cast, drivable free-space
@dataclass
class PolarDbscanTuning: ...   # eps_r_m, min_az_deg, veh_width_m, eps_vr_mps, min_pts, single-pt far birth
@dataclass
class ImmEkfTuning: ...        # Markov PI, CV/CA noise sigmas (sa_lat/lon, sj_lat/lon), damping, P0 diag, lat vel clamp
@dataclass
class GtrackTuning: ...        # Max tracks, chi2 & hard gates, sidelobe/Doppler consistency, Bayesian existence, coasting, merge, birth, static dominance
@dataclass
class TrackPromoterTuning: ... # Z-trust filter, parked-vehicle/pole heuristics, OBB pads, promotion slot association & lifecycle
@dataclass
class EngineArbitrationTuning: ... # Cross-path moving D* OBB carve-out & mutual exclusion thresholds

@dataclass
class TrackerTuning:
    use_json_profiles: bool = True
    ego: EgoMotionTuning = field(default_factory=EgoMotionTuning)
    physics: PhysicsTuning = field(default_factory=PhysicsTuning)
    grid: OccupancyGridTuning = field(default_factory=OccupancyGridTuning)
    scene: SceneAnalyzerTuning = field(default_factory=SceneAnalyzerTuning)
    dbscan: PolarDbscanTuning = field(default_factory=PolarDbscanTuning)
    imm: ImmEkfTuning = field(default_factory=ImmEkfTuning)
    gtrack: GtrackTuning = field(default_factory=GtrackTuning)
    promoter: TrackPromoterTuning = field(default_factory=TrackPromoterTuning)
    arbitration: EngineArbitrationTuning = field(default_factory=EngineArbitrationTuning)

DEFAULT_TUNING = TrackerTuning()
```

---

### 2. Stage 0 — Ego-Motion (`ego/`)

#### [NEW] [ego/doppler_ransac.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/ego/doppler_ransac.py)
- Extracts the deterministic 2-point Doppler RANSAC solver (`estimate_ego_doppler_ransac(...)`) cleanly out of `EgoMotionEstimator`, reading all thresholds from `EgoMotionTuning`.

#### [NEW] [ego/ego_motion.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/ego/ego_motion.py)
- Houses `EgoMotionEstimator`: tiered CAN/IMU/RANSAC fusion, stuck-CAN watchdogs, EMA smoothing, and grade-safe ZUPT standstill lock, reading all constants from `EgoMotionTuning`.

#### [NEW] [ego/__init__.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/ego/__init__.py)
- Exports `EgoMotionEstimator`, `estimate_ego_doppler_ransac`.

#### [DELETE] [ego_motion.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/ego_motion.py) *(if Option A approved)*

---

### 3. Stage 1 — Physics & Multipath (`physics/`)

#### [NEW] [physics/multipath_tagger.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/physics/multipath_tagger.py)
- Extracts all 6 non-destructive geometric multipath detectors into focused, readable helper functions:
  - `tag_bpm_elevation_ghosts(...)`
  - `tag_sidelobe_double_bounce_wake(...)`
  - `tag_mirror_wall_ghosts(...)`
  - `tag_parallel_wall_bounce(...)`
  - `tag_behind_structure_ghosts(...)`
  - Orchestrated by `tag_multipath_points(...)` using `RadarSensorProfile` + `PhysicsTuning`.

#### [NEW] [physics/physics_preprocessor.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/physics/physics_preprocessor.py)
- Houses `PointPhysicsPreprocessor`: polar kinematics, Excess SNR, Z-trust, adaptive motion classification, static occupancy/facade prior demotion, and cluster-level static veto, then delegates multipath tagging to `multipath_tagger.py`.

#### [NEW] [physics/__init__.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/physics/__init__.py)
- Exports `PointPhysicsPreprocessor`, `tag_multipath_points`.

#### [DELETE] [physics_preprocessor.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/physics_preprocessor.py) *(if Option A approved)*

---

### 4. Stage 2A — DOGMa Static Occupancy Grid & Static Tracker (`grid/`)

#### [NEW] [grid/occupancy_grid.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/grid/occupancy_grid.py)
- Houses `StaticOccupancyGrid`: 7-channel contiguous grid tensor, exact inverse ego warp, dynamic OBB carve-out, vectorized free-space ray carving, per-cell log-odds/SNR/Z/micro-Doppler updates, and semantic cell classification (`OVERHEAD_SIGN`, `FOLIAGE`, `OBJECT`).
- Delegates static obstacle CCL + persistent S* tracking + cross-cell VRU promotion to `StaticObjectTracker` (`grid/static_tracker.py`).

#### [NEW] [grid/static_tracker.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/grid/static_tracker.py)
- Extracts `_StaticTrackSlot` and `StaticObjectTracker`: gap-bridging static obstacle CCL, residual guardrail extraction, two-tier safety gating, world-anchored S* ID association (`10001+`), coasting, and perpendicular zero-Doppler VRU cross-cell motion promotion.

#### [NEW] [grid/__init__.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/grid/__init__.py)
- Exports `StaticOccupancyGrid`, `StaticObjectTracker`.

#### [DELETE] [occupancy_grid.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/occupancy_grid.py) *(if Option A approved)*

---

### 5. Stage 2A-2 / 2C / 2D — Scene Classifier, Road Corridor & Track Promoter (`scene/`)

#### [NEW] [scene/connected_components.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/scene/connected_components.py)
- Extracts reusable 2D grid geometry primitives:
  - `extract_ccl(mask, dy_rad, dx_rad)`
  - `compute_component_pca(comp, ...)`
  - `compute_behind_free_frac(cx_m, cy_m, log_odds, ...)`
  - `point_in_obb(...)` and `obb_overlaps(...)` (shared by `structure_classifier.py`, `track_promoter.py`, and `engine.py`!).

#### [NEW] [scene/structure_classifier.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/scene/structure_classifier.py)
- Extracts the 5-class DOGMa Scene Classifier out of `road_corridor.py`:
  - Step 2A: Building vs. Wall isotropic PCA classification + crossing-pedestrian wake guard
  - Step 2B: Column-band walls + building corner absorption
  - Step 2C: Range-adaptive deterministic `POLE_EXEMPT` rescue & `FOLIAGE_CURB` pass
  - Step 2D: Persistent structure IDs (`W1`, `B1`, `F1`), parallel-wall NMS, and OBB overlap priority deduplication.

#### [NEW] [scene/road_corridor.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/scene/road_corridor.py)
- Houses `SceneStructureAnalyzer` (slimmed from 1,008 lines to ~340 lines):
  - Curvature-predicted ego centerline `x_c(y)` & warped zone grid prior
  - Calls `StructureClassifier` for disjoint masks & detections
  - Row-by-row outward free-space ray-cast & asymmetric temporal smoothing
  - Per-cell 2D BEV `zone_grid` construction
  - Stage 2C `compute_drivable_freespace(...)` (obstacle-carved & horizon-limited corridor).

#### [NEW] [scene/track_promoter.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/scene/track_promoter.py)
- Moves `TrackPromotionGate` into `scene/`, wired to `TrackPromoterTuning` and sharing `obb_overlaps` from `scene/connected_components.py`.

#### [NEW] [scene/__init__.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/scene/__init__.py)
- Exports `SceneStructureAnalyzer`, `StructureClassifier`, `TrackPromotionGate`, `extract_ccl`, `compute_component_pca`, `obb_overlaps`.

#### [DELETE] [road_corridor.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/road_corridor.py) & [track_promoter.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/track_promoter.py) *(if Option A approved)*

---

### 6. Stage 2B — Dynamic Tracking (`tracking/`)

#### [NEW] [tracking/polar_dbscan.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tracking/polar_dbscan.py)
- Moves `polar_dbscan_2d(...)` into `tracking/`, defaulting its parameters from `PolarDbscanTuning` (while still accepting optional explicit keyword overrides for unit tests).

#### [NEW] [tracking/imm_ekf.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tracking/imm_ekf.py)
- Extracts ALL 6D 2-Model CV/CA IMM-EKF linear algebra out of `gtrack_dynamic_tracker.py`:
  - `build_cv_ca_F_Q(model_id, dt, imm_tuning)`
  - `ego_compensate_state(x, P, ego)`
  - `polar_measurement_model(x, v_sens_x, v_sens_y)` (`h` and 3x6 Jacobian `H`)
  - `imm_predict(x_models, P_models, mu, dt, ego, PI, imm_tuning)`
  - `imm_update_polar(x_models, P_models, mu, z_polar, R_polar, v_sens_x, v_sens_y)`
  - `imm_fuse(x_models, P_models, mu)`
  - `wrap_angle` & `sigmoid` helpers.

#### [NEW] [tracking/static_arbitration.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tracking/static_arbitration.py)
- Extracts DOGMa / SceneAnalyzer static-vs-dynamic overlap consensus (`classify_static_overlap(...)`), birth static-overlap gating (`allow_dynamic_birth_on_static(...)`), and the Stage 6B static-dominance pruner (`should_prune_by_static_dominance(...)`), all wired to `GtrackTuning`.

#### [NEW] [tracking/gtrack_manager.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tracking/gtrack_manager.py)
- Houses `_DynamicSlot` and `GtrackDynamicTracker` (slimmed from 1,014 lines to ~360 lines):
  - Polar Mahalanobis point-to-track allocation + zero-Doppler crossing VRU fallback
  - Calls `imm_ekf.py` for predict/update
  - Range-rate vs. Doppler sidelobe consistency guard
  - Bayesian existence, confirmation, stationary-clutter pruner, coasting, merging, Polar DBSCAN birth, and `TrackOutput` emission.

#### [NEW] [tracking/__init__.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tracking/__init__.py)
- Exports `GtrackDynamicTracker`, `polar_dbscan_2d`.

#### [DELETE] [polar_dbscan.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/polar_dbscan.py) & [gtrack_dynamic_tracker.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/gtrack_dynamic_tracker.py) *(if Option A approved)*

---

### 7. Top-Level Facade, Profile & Tests

#### [MODIFY] [engine.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/engine.py)
- Accepts optional `tuning: Optional[TrackerTuning] = None` in `RadarPerceptionEngine.__init__(profile=None, tuning=None)` (defaults to `DEFAULT_TUNING`).
- Imports all stage classes from their clean subpackages (`ego`, `physics`, `grid`, `scene`, `tracking`) and passes `self.tuning` down to every stage.
- Uses `EngineArbitrationTuning` for cross-path OBB mutual exclusion.

#### [MODIFY] [profile.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/profile.py)
- Retains full `.from_json()` / `.load_default()` compatibility for `RadarSensorProfile` and `SceneStructureProfile`, with clear docstrings cross-referencing `tuning.py`.

#### [MODIFY] [__init__.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/__init__.py)
- Exports `TrackerTuning`, `DEFAULT_TUNING`, and all stage classes (`EgoMotionEstimator`, `PointPhysicsPreprocessor`, `StaticOccupancyGrid`, `SceneStructureAnalyzer`, `GtrackDynamicTracker`, `TrackPromotionGate`, `polar_dbscan_2d`) alongside existing public API symbols.

#### [MODIFY] [tests/test_perception_core.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tests/test_perception_core.py) & [tests/test_track_promoter.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tests/test_track_promoter.py)
- Update the 3 direct sub-module imports to the new subpackages (`ego.ego_motion`, `physics.physics_preprocessor`, `scene.track_promoter`).
- Add a dedicated unit test verifying that passing a custom `TrackerTuning` instance cleanly overrides stage parameters without mutating `DEFAULT_TUNING`.

---

## Verification Plan

### Automated Tests

1. **Full Python Perception Core & Native C++ Parity Suite (35 existing tests + new tuning-override test):**
   ```powershell
   conda run -n roadsense-mcap python -m unittest discover -s tools/radar_perception_core/tests -v
   ```
   - All 35 existing tests (including `test_native_parity.py` comparing Python vs. compiled `radar_perception.dll`) MUST pass with **zero regressions** and identical numerical results.
2. **External Caller Import Smoke Check:**
   ```powershell
   conda run -n roadsense-mcap python -c "import tools.radar_perception_core as rpc; import tools.radar_perception_core.replay_benchmark; import tools.radar_perception_core.mcap_writers; print('OK:', rpc.DEFAULT_TUNING)"
   ```
3. **Line-Count & Hygiene Audit:**
   Verify that no core algorithmic file exceeds ~380 lines and that zero hardcoded tuning magic numbers remain scattered outside `tuning.py` / `profile.py`.

### Manual Verification

1. Open `tools/radar_perception_core/tuning.py` in your editor and verify that every tuning knob you typically adjust (DBSCAN epsilons, IMM process noise, GTRACK gates, DOGMa decay/thresholds, Scene Classifier rules, Track Promoter heuristics) is easy to locate in one place.
2. Browse the subpackages (`ego/`, `physics/`, `grid/`, `scene/`, `tracking/`) and confirm each major algorithmic block is cleanly isolated and mirrors `app/src/main/cpp/radar_perception_core/src/`.
3. Once verified, we will proceed to **Phase 2: C++ Mirroring** (`tuning_params.hpp` + C++ module alignment + DLL rebuild + parity test verification).
