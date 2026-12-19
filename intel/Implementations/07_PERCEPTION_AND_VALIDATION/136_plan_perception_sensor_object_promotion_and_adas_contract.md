# Plan #136: Perception Sensor Architecture — Semantic Static Promotion & ADAS Object Contract

> **Status:** Phase A Implemented (Python Core) — Ready for Phase B `v3` Foxglove Verification (Phase C C++17/Android Held Pending Review)  
> **Parent Roadmap:** [`130_plan_radar_characterization_and_custom_perception_tracker.md`](130_plan_radar_characterization_and_custom_perception_tracker.md) & Plan `#132B/#132C`  
> **Scope:** Python Reference (`tools/radar_perception_core/`), Shared C++17 Core (`app/src/main/cpp/radar_perception_core/`), Android JNI/BEV, and Foxglove `/radar/custom_tracks`  
> **Date:** 2026-12-18  

---

## 1. Executive Summary & Architectural Diagnosis

### 1.1 How Our Current Pipeline Actually Works
Right now, `RadarPerceptionEngine` runs a **dual-path architecture with cross-path arbitration**:
1. **Stage 1 (`PhysicsPreprocessor`):** Compensates ego velocity and labels each raw radar point as `STATIC_STATIONARY`, `DYNAMIC_MOVING`, `AMBIGUOUS`, or `MULTIPATH_GHOST`.
2. **Stage 2A (`StaticOccupancyGrid` + `SceneStructureAnalyzer` / DOGMa):** Accumulates stationary points into a $0.5\text{ m}$ ego-warped grid, classifies spatial clusters into 6 semantic types (`BUILDING`, `WALL`, `FOLIAGE_CURB`, `POLE_EXEMPT`, `HARD_GUARD`, `ROAD_OBJECT`), and extracts `S10001+` static tracks from the remaining `obstacle_cand_mask`.
3. **Stage 2B (`GtrackDynamicTracker`):** Tracks moving points with a 2-Model IMM-EKF (`CV + CA`) into `D1..9999` (`VEHICLE`, `VRU`, `UNKNOWN`), using DOGMa as a static-dominance veto so static clutter never spawns false moving tracks.

### 1.2 The Architectural Gap Today
Even though `SceneStructureAnalyzer` already knows **what** each static cluster is, that intelligence is **lost** before `/radar/custom_tracks` is published:
- Every static track (`S10001+`) is flattened into a generic `class_hint = "STATIC_OBSTACLE"`, whether it is a **parked car blocking the lane**, a **metallic light pole**, or a **curb edge**.
- `/radar/sceneanalyzer` contains **every** raw structural cluster (often 10–25 shapes/frame including distant foliage, background walls, and outer-corridor fragments) that downstream ADAS controllers should never have to filter.
- Downstream **FCW / AEB / BSD** controllers cannot safely consume `/radar/custom_tracks` directly without re-implementing clutter filtering.

### 1.3 Target Vision: "Tracker as a Trustworthy Perception Sensor"
We establish a strict **Automotive Perception Boundary** separating **Perception** from **ADAS Decision Logic**:

```mermaid
flowchart LR
    subgraph PERCEPTION["Perception Sensor Core (C++17 / Python)"]
        P1["Stage 1: Physics & Multipath"] --> P2["Stage 2A: DOGMa Grid +\nSceneStructureAnalyzer"]
        P1 --> P3["Stage 2B: Dynamic IMM-EKF\n(D1..9999)"]
        P2 --> P4["Stage 2D (NEW):\nSemantic Promotion &\nADAS Relevance Gate"]
        P3 --> P4
        P2 --> P5["Stage 2C: Drivable\nFree-Space Corridor"]
    end

    subgraph CONTRACT["Clean Perception Output Contract"]
        O1["/radar/custom_tracks\n(Trustworthy ADAS Object List:\nID, Class, Kinematics, Confidence, Zone)"]
        O2["/radar/road_corridor\n(20 Hz Drivable Envelope:\ndrivable_length_m, x_left/right_free)"]
    end

    subgraph ADAS["Downstream ADAS Controllers (Pure Consumers)"]
        A1["FCW / AEB Controller"]
        A2["BSD / LCA Controller"]
        A3["ACC / Cut-In Logic"]
    end

    P4 --> O1
    P5 --> O2
    O1 --> A1
    O1 --> A2
    O1 --> A3
    O2 --> A1
```

- **Perception Core owns:** Multipath rejection, ego-motion compensation, static/dynamic arbitration, DOGMa semantic classification, **smart promotion**, temporal confirmation, and relevance gating.
- **ADAS Controllers own:** Only TTC, warning stages, braking/haptic logic, and blind-spot alerts—treating `/radar/custom_tracks` as **100% clutter-free ground-truth objects**.

---

## 2. Smart Promotion Policy: What Enters `/radar/custom_tracks`?

Not every DOGMa structure belongs in `/radar/custom_tracks`. We introduce **Stage 2D (`TrackPromotionGate`)** with a deterministic **Promote vs. Keep-in-Corridor vs. Suppress** matrix:

| Source / DOGMa Class | Promote to `/radar/custom_tracks`? | Promoted `object_class` | Strict Promotion Criteria (Zero-Clutter Gate) |
| :--- | :---: | :--- | :--- |
| **Dynamic IMM-EKF (`D1..9999`)** | **Always** *(if confirmed/coasted)* | `VEHICLE` / `VRU` / `MOVING_UNKNOWN` | Existing IMM-EKF confirmation + DOGMa static-dominance veto (`Part A`). |
| **`HARD_GUARD` (in-path `\|x\| <= 2.2 m`)** | **Always** *(highest static priority)* | `PARKED_VEHICLE` *(if $L \ge 2.2\text{ m}$ & $W \ge 1.0\text{ m}$)* or `STATIC_HAZARD` | `hits >= 3`, `log_odds >= 2.8`, inside ego path. Critical for Stationary-Target FCW/AEB! |
| **`ROAD_OBJECT` (in drivable road / shoulder)** | **Conditional** | `PARKED_VEHICLE` or `STATIC_HAZARD` | Must lie inside `ZONE_DRIVABLE_ROAD` or within `<= 3.8 m` of ego centerline, `hits >= 4`, `existence_prob >= 0.70`, not behind a wall. |
| **`POLE_EXEMPT` (metallic pole/post)** | **Conditional (Near-Road Only)** | `POLE` | Must be within `<= 4.5 m` of ego centerline (or inside `x_left_free..x_right_free + 1.0 m`) AND temporally confirmed (`hits >= 4`). Distant outer poles stay diagnostic-only. |
| **`WALL` (perpendicular / dead-ahead or intruding)** | **Only if Path-Blocking / Close Barrier** | `WALL_BARRIER` | **Never** promote ordinary parallel roadside walls as clutter boxes! Promote **ONLY** if: (a) perpendicular/dead-ahead (`min_d_center <= 2.2 m`, e.g., T-junction / dead-end wall `S11289`), OR (b) closely encroaching `< 2.5 m` laterally. Regular side walls are already represented cleanly by `/radar/road_corridor`! |
| **`BUILDING`** | **Only if Path-Blocking Corner** | `WALL_BARRIER` | Same rule as `WALL`: side buildings define the corridor boundary; only intruding corners (`min_d_center <= 2.2 m`) are promoted as a physical stop-hazard. |
| **`FOLIAGE_CURB`** | **NEVER** | *(Suppressed)* | Always stays in `/radar/sceneanalyzer` (diagnostic) and road boundary estimation. **Zero** foliage objects in `/radar/custom_tracks`. |
| **Weak / `ZONE_BEYOND_STRUCTURE` / `OVERHEAD`** | **NEVER** | *(Suppressed)* | Hard-rejected before object list assembly. |

> [!IMPORTANT]
> **Why Parallel Side Walls & Foliage Stay in `/radar/road_corridor` (Not `/radar/custom_tracks`):**
> A 30-meter compound wall or tree line is a **free-space boundary**, not a discrete target for FCW/BSD. Representing continuous boundaries in `/radar/road_corridor` (`x_left_free_m`, `x_right_free_m`, `drivable_length_m`) while promoting only **discrete hazards** (moving vehicles, VRUs, parked cars, road poles, and dead-ahead walls) keeps `/radar/custom_tracks` sparse, stable, and immediately consumable by ADAS controllers.

---

## 3. Upgraded Perception Output Contract (`TrackOutput` / `RpcTrackOutput`)

To make `/radar/custom_tracks` a complete, self-describing perception sensor interface, we expand `RpcTrackOutput` (C++17 ABI v2) and `TrackOutput` (Python) with 4 clean semantic & ADAS metadata fields:

### 3.1 Enriched Object Class Taxonomy (`RPC_CLASS_*`)
| Code | Enum Name | Meaning | Typical ADAS Use |
| :---: | :--- | :--- | :--- |
| `0` | `UNKNOWN` | Unclassified confirmed object | Generic caution |
| `1` | `VEHICLE` | Moving car / truck / bus / 2-wheeler | FCW, AEB, ACC, BSD |
| `2` | `VRU` | Moving pedestrian / cyclist | VRU-FCW, AEB |
| `3` | `PARKED_VEHICLE` | Confirmed stationary vehicle in lane or shoulder | Stationary-Vehicle FCW, Cut-around |
| `4` | `STATIC_HAZARD` | Confirmed stationary in-road obstacle (non-vehicle) | Stationary FCW / Free-space block |
| `5` | `POLE` | Confirmed near-road metallic pole / sign post | Lateral clearance / Low-speed AEB |
| `6` | `WALL_BARRIER` | Dead-ahead or path-encroaching wall/building barrier | Dead-end stop / Corridor pinch |

### 3.2 New Fields on `RpcTrackOutput` & `TrackOutput`
1. **`z` (`float`)**: Ground-referenced height estimate (median elevation of constituent points, `0.0` if low `z_trust`).
2. **`semantic_source` (`int32_t`)**: `0 = DYNAMIC_EKF`, `1 = DOGMA_STATIC`, `2 = SCENE_PROMOTED` (auditability without burdening ADAS logic).
3. **`adas_zone` (`int32_t`)**:
   - `0 = IN_PATH` (`|d_lat| <= 1.8 m` along curved ego trajectory — direct FCW/AEB zone)
   - `1 = ADJACENT_LANE` (`1.8 m < |d_lat| <= 4.2 m` — cut-in / overtake / shoulder zone)
   - `2 = BSD_REAR_SIDE` (lateral blind-spot zone when applicable)
   - `3 = OUTER_CONTEXT` (`> 4.2 m` — informational only)
4. **`class_confidence_pct` (`int32_t`, `0..100`)**: Separate from `existence_prob` / `confidence_pct` so ADAS knows both *"is something physically there?"* and *"how sure are we of its class?"*.

### 3.3 Strict Temporal Stability & Anti-Flicker Gate (Stage 2D)
Before any promoted static object appears in `/radar/custom_tracks`:
- **Confirmation Hysteresis:** Requires `hits >= 3` (`IN_PATH`) or `hits >= 4` (`ADJACENT_LANE`) before becoming `CONFIRMED`. Tentative (`state = 1`) static fragments can be filtered out by default for ADAS consumers (`confirmed_only = true`).
- **Ego-Warped Persistent Static IDs:** Carry over the existing ego-warped association (`S10001+`) so a parked car or pole keeps the **exact same ID** as ego approaches from `35 m` down to `2 m`.
- **Single-Owner Guarantee (Zero Overlap):** Enforce a final deduplication pass so **no two tracks** (Dynamic `D*` vs Static `S*`, or `S*` vs Promoted `WALL_BARRIER`/`POLE`) ever overlap in physical footprint. Priority: `CONFIRMED DYNAMIC D* > IN_PATH HARD_GUARD/PARKED_VEHICLE > POLE > WALL_BARRIER`.

---

## 4. User Review Required (Open Design Decisions)

Before we write code, please confirm your preferences on these 4 design choices:

1. **Parallel Side Walls in `/radar/custom_tracks`:**
   - **(A — Recommended):** Keep ordinary parallel roadside walls/buildings **out** of `/radar/custom_tracks` (they stay in `/radar/road_corridor` + `/radar/sceneanalyzer`), and promote walls/buildings to `/radar/custom_tracks` **only** when they block or encroach on the path (`min_d_center <= 2.2 m`, e.g., dead-end wall `S11289`).
   - **(B):** Also promote close parallel side walls (`<= 4.5 m`) into `/radar/custom_tracks` as `WALL_BARRIER` objects so BSD/LKA sees them directly in the object list.
2. **Tentative (`state = 1`) Tracks in `/radar/custom_tracks`:**
   - **(A — Recommended):** Emit **only `CONFIRMED` & `COASTED`** tracks in `/radar/custom_tracks` (zero tentative 1-frame blips), and keep diagnostic tentative tracks in a separate optional flag/debug topic if ever needed.
   - **(B):** Keep emitting `TENTATIVE` tracks in `/radar/custom_tracks` with `state = 1` and let ADAS filter by `state == CONFIRMED`.
3. **Pole Promotion Radius:**
   - Is `<= 4.5 m` from ego centerline (with `hits >= 4` and tightened Stage A `POLE_EXEMPT` thresholds) the right lateral corridor for promoting `POLE` into `/radar/custom_tracks`, or would you prefer tighter (`<= 3.5 m`)?
4. **Implementation Order:**
   - **(A — Recommended):** Implement & verify in **Python first** on `session_20261216_165154` + `session_20261217_170854` in Foxglove (color-coded by the new `PARKED_VEHICLE` / `POLE` / `WALL_BARRIER` / `VEHICLE` / `VRU` classes), and once you visually approve the clean object list, mirror 1:1 into **C++17 + Android JNI/BEV + Sidecar v2**.

---

## 5. Phased Implementation Plan

### Phase A — Python Reference & Foxglove Visual Validation (`tools/radar_perception_core/`)
1. **`data_models.py`:** Add `z`, `semantic_source`, `adas_zone`, `class_confidence_pct` to `TrackOutput`, and expand `class_hint` to the 7-class taxonomy (`VEHICLE`, `VRU`, `PARKED_VEHICLE`, `STATIC_HAZARD`, `POLE`, `WALL_BARRIER`, `UNKNOWN`).
2. **`track_promoter.py` *(New modular file)*:** Implement Stage 2D (`TrackPromotionGate`):
   - Semantic matching between `StaticOccupancyGrid` `S*` tracks and `SceneStructureAnalyzer` detections (`HARD_GUARD`, `ROAD_OBJECT`, `POLE_EXEMPT`, path-blocking `WALL`/`BUILDING`).
   - Heuristic vehicle-size classifier (`PARKED_VEHICLE` vs `STATIC_HAZARD` using PCA `l_maj`, `l_min`, `area_m2`, and `excess_snr_mean`).
   - `adas_zone` assignment against the curved ego centerline (`x_center_m`).
   - Strict zero-overlap arbitration & tentative-track gate.
3. **`engine.py`:** Wire Stage 2D cleanly between Part A mutual exclusion and Stage 2C drivable free-space refinement.
4. **`replay_benchmark.py` / `mcap_writers.py`:** Color-code `/radar/custom_tracks` in Foxglove by the new semantic class (`Cyan = VEHICLE`, `Magenta = VRU`, `Orange = PARKED_VEHICLE`, `Amber = STATIC_HAZARD`, `Gold = POLE`, `Crimson = WALL_BARRIER`) and include `class_hint`, `adas_zone`, and `confidence_pct` in track labels & metadata.

### Phase B — Quantitative & Visual Verification
- Replay `session_20261216_165154` (labeled scenarios W1–W11) and `session_20261217_170854`:
  - Assert **0%** `FOLIAGE_CURB` leakage into `/radar/custom_tracks`.
  - Assert **0%** `D*` / `S*` overlap.
  - Verify `S11289` (dead-end wall) promotes as `WALL_BARRIER (IN_PATH)`, `S11721` (parked car) promotes as `PARKED_VEHICLE`, and `S12134`/`ID 7082` (near-road poles) promote as `POLE`.

### Phase C — 1:1 C++17 Core, JNI & Android BEV Parity (`app/src/main/cpp/radar_perception_core/`)
- Bump `RPC_ABI_VERSION` and add `src/scene/track_promoter.hpp/.cpp` mirroring `track_promoter.py` cleanly.
- Update `RpcTrackOutput` in `include/rpc_types.h`, `jni_bridge.cpp`, `native_engine.py`, `sidecar_reader.py`, and Android `BevGlVertexPacker.kt` so live phone BEV displays the exact same color-coded semantic classes.
- Run full C++ vs Python parity test suite (`test_native_parity.py`) and `./gradlew testDebugUnitTest --no-daemon`.
