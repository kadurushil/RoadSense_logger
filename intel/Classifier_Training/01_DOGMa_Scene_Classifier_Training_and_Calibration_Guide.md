# DOGMa Scene Classifier — Training, Calibration & Fine-Tuning Guide

> **Location:** `intel/Classifier_Training/01_DOGMa_Scene_Classifier_Training_and_Calibration_Guide.md`  
> **Navigation Hub:** [`00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md`](00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md)  
> **Parent Roadmap:** [`130_plan_radar_characterization_and_custom_perception_tracker.md`](../Implementations/07_PERCEPTION_AND_VALIDATION/130_plan_radar_characterization_and_custom_perception_tracker.md) & Plan `#132C`  
> **Active Manifest:** [`reports/phase2_benchmarks/scenario_manifest_20261216_165154.json`](../../reports/phase2_benchmarks/scenario_manifest_20261216_165154.json)  
> **Last Updated:** 2026-12-17  

---

## 1. Purpose & Core Idea (Zero-Manual-Point-Labeling)

Manually clicking and labeling tens of thousands of individual 77 GHz radar points is slow, noisy, and unsustainable. Instead, RoadSense trains and fine-tunes its **DOGMa `SceneStructureAnalyzer`** using **Region-Level Weak Supervision**:

1. During a drive, the operator taps **`EVENT`** when entering a clean physical scenario (wall, foliage curb, building corner, parked car, pole, etc.) and **`BRAKE`** when leaving it.
2. In post-processing, the operator provides a short plain-English description of each `EVENT → BRAKE` window (e.g., *"Left `[-8, -2] m` is a tall building wall; right `[3.5, 8] m` is dense foliage; `S11285` is a foliage false static track"*).
3. Meanwhile, our **Vision MCAP** (`*_with_vision.mcap`) automatically supplies ground-truth 3D bounding boxes for vehicles (`car`, `truck`, `bus`, `motorcycle`, `person`) on the road.
4. An offline calibration script (`calibrate_scene_priors.py`) replays the DOGMa occupancy grid over all labeled windows and automatically extracts a **6-feature physics fingerprint** for every grid cluster inside each labeled region—generating **tens of thousands of labeled training examples** with zero manual point clicking.

```mermaid
flowchart LR
    A["Field Drive\n(EVENT -> BRAKE Bookmarks)"] --> B["Scenario Manifest\n(Region Labels + Watch IDs)"]
    V["Vision MCAP\n(Auto Vehicle Boxes)"] --> C["calibrate_scene_priors.py\n(DOGMa 6-Feature Extractor)"]
    B --> C
    C --> D["Labeled 6-Feature Dataset\n(P10 / P50 / P90 per Class)"]
    D --> E["Stage A: scene_structure_profile.json\n(Interpretable Physics Thresholds)"]
    D --> F["Stage B (Future): Tiny ML Tree / MLP\n(<0.05 ms on Android)"]
    E --> G["Per-Scenario Scorecard\n& Cross-Validation"]
    G --> H["Python Verified in Foxglove\n-> 1:1 C++17 & Android Port"]
```

---

## 2. Locked 5-Class Structural Taxonomy & Tracker Actions

The upgraded `SceneStructureAnalyzer` classifies DOGMa clusters into **5 mutually exclusive classes**:

| Class | Physical Meaning | Downstream Action Outside `2.2 m` Hard Inner Safety Gate |
| :--- | :--- | :--- |
| **`BUILDING`** | Deep, solid, or L-shaped building mass / facade | Suppress `S*` static boxes; carve road boundary |
| **`WALL`** | Continuous linear compound wall, retaining wall, or guardrail | Suppress `S*` static boxes; soft-raise `D*` birth confirmation |
| **`FOLIAGE_CURB`** *(New)* | Porous, shimmering tree lines, hedges, or roadside bushes | Suppress `S*` static boxes; soft-raise `D*` birth confirmation (never hard-block emerging VRUs) |
| **`ROAD_OBJECT`** | Solid in-corridor obstacle or parked vehicle (`HARD_GUARD` when inside `±2.2 m`) | **Keep `S*` active** (protected collision hazard) |
| **`POLE_EXEMPT`** | Compact, high-contrast metallic pole/post embedded inside a wall/curb | **Keep `S*` active** (rescued from wall suppression) |

### Additional Locked Guardrails
- **Hard Inner Safety Gate (`|x| <= 2.2 m`):** Never suppresses static vehicles, perpendicular dead-ahead walls, or VRUs directly in ego's path.
- **Weak Boundary-Speck Cleanup:** Outside the `2.2 m` gate, isolated `1–2` cell low-persistence specks inside `ZONE_ROAD_BOUNDARY` are suppressed from spawning amber `S*` static tracks.
- **Asymmetric Road Corridor:** Uses **independent Left & Right EMA-smoothed widths**, each clamped to `[2.2 m, 10.0 m]`, so asymmetric roads (e.g., close wall on left, wide lane on right) stay clean without jagged per-row edges.

---

## 3. The 6-Feature Physics Fingerprint (What the Classifier Learns)

For every occupied DOGMa cluster (`>= 2–4` cells), `SceneStructureAnalyzer` computes 6 physical descriptors:

1. **Geometry & Solidity:** Major axis `L_maj`, minor axis `L_min`, occupied area `area_m2`, elongation `eig_ratio`, and `solidity = area_m2 / max(L_maj * L_min, 0.25)`.
   - *Separates:* L-shaped building corners (low solidity, large `L_maj × L_min`) vs. long thin walls (high `eig_ratio`) vs. compact parked cars.
2. **Temporal Persistence (`hits` & `log_odds`):** Average cumulative radar hits per cell and mean occupancy log-odds.
   - *Separates:* Solid brick/concrete walls (`3.4–5.5` hits/cell, `log_odds ≈ 4.3`) vs. shimmering leaves/foliage (`1.5–2.2` hits/cell, `log_odds ≈ 3.4`).
3. **Porosity / Behind-Object Free-Space Shadow (`behind_free_frac`):** Samples the `1.5–3.5 m` radial band *behind* the cluster away from ego.
   - *Separates:* Solid buildings & retaining walls (zero free-space carving behind them) vs. porous trees, poles, and isolated vehicles (rays pass behind/around them).
4. **SNR Texture (`mean_ex_snr`, `p90_ex_snr`, `snr_var`):** Excess SNR level, peak contrast above local neighbors, and frame-to-frame SNR variance.
   - *Separates:* Metallic light poles (sharp `+6.5 dB` peak, low variance, `>= +3.0 dB` contrast over curb) vs. diffuse masonry/foliage.
5. **Road-Tangent Alignment (`delta_road_angle_deg`):** Angle difference between cluster PCA major axis and local road tangent.
   - *Separates:* Road-parallel walls & foliage curbs (`<= 25°`) vs. angled building facades / perpendicular walls (`45°–90°`).
6. **Neighborhood Patchiness (Outer-Curb Grouping):** Checks whether a small `1–2 m` outer-corridor clump sits in a lateral band alongside other low-hit clumps along the same curb line.
   - *Separates:* Disconnected `FOLIAGE_CURB` clumps (`1.0–2.0 m` each) from an isolated solid `PARKED_VEHICLE`.

---

## 4. Two-Stage Fine-Tuning Workflow

### Stage A — Interpretable Physics Priors (`scene_structure_profile.json`) *(Active Now)*
1. Replay all labeled windows from `scenario_manifest_<session>.json` + Vision vehicle boxes.
2. Compute per-class P10 / P50 / P90 feature tables across all 5 classes.
3. Fit clean, non-overlapping decision thresholds into `reports/phase2_benchmarks/scene_structure_profile.json`.
4. Score every scenario window (`W1–W11`) with explicit pass/fail assertions (e.g., `S11285` suppressed as `FOLIAGE_CURB`, `S11289` preserved as `HARD_GUARD`, `W919/W926/W940` kept as `WALL`).
5. **Cross-validate** on `session_20261209_172815` (narrow alley `3141–3840` + light pole `ID 7082`) to guarantee zero regressions on earlier clean-DSP drives.
6. Verify visually in Foxglove using Python first, then mirror 1:1 into C++17 (`app/src/main/cpp/radar_perception_core/`) and bundle `scene_structure_profile.json` in Android `app/src/main/assets/`.

### Stage B — Lightweight ML Classifier Drop-In *(Future, After 3–5 Labeled Drives)*
- Because Stage A saves the exact labeled 6-feature dataset (CSV/Parquet) from every drive, once enough diverse Indian-road drives are accumulated, a tiny Decision Tree / Random Forest / shallow MLP can be trained directly on the exact same 6-feature table and exported as pure C++17 `if/else` or tiny float weights (`< 0.05 ms` inference on Android).

---

## 5. Living Field Evidence Log (`session_20261216_165154`)

### Scenario 1 — Straight Wall + Dense Foliage + Front Perpendicular Wall (`W2: Event #5 → Brake #6`)
- **Time / Frames:** `02:41.0 – 02:57.4` | Radar `3215–3544` | Camera `4805–5299`
- **Watch IDs:** `W919`, `W926`, `W940` (left tall wall — correct), `S11285` (right foliage — false static track to reclassify as `FOLIAGE_CURB`), `S11289` (front perpendicular wall — correct, must keep)

| Measured Region | Occupied Cells (P50) | Log-Odds (P50) | Avg Hits/Cell (P50) | Excess SNR (P50 / P90) | Key Insight |
| :--- | ---: | ---: | ---: | ---: | :--- |
| **Left Tall Building Wall** (`x ∈ [-8, -2] m`) | 46.5 (P90: 96) | 4.28 | **3.41** | +3.8 / +10.0 dB | Continuous `10 m` sheet (`eig = 42–64`) → cleanly `WALL`. |
| **Right Dense Foliage** (`x ∈ [3.5, 8] m`) | 15.0 (3× sparser) | 3.40 | **1.96** | +6.2 / +10.1 dB | Breaks into patchy `1–2 m` clumps with low hits (`1.6–2.4`) → currently leaks into `S*` (`S11285`); prime signature for `FOLIAGE_CURB`. |
| **Front Perpendicular Wall** (`x ∈ [-5, 5] m`, `fr 3450–3544`) | 82.0 (P90: 103) | 4.35 | **5.46** | +7.5 / +12.6 dB | Inside `±2.2 m` Hard Inner Gate → correctly protected as `HARD_GUARD` (`S11289`). |

### Scenario 2 — Building Corner + Side Alley (`W2_CORNER: around Brake #6`)
- **Time / Frames:** `02:54.0 – 03:04.0` (Brake `#6` at `02:57.4`) | Radar `3480–3680` | Camera `5200–5500`
- **Watch IDs:** `S11405` (false static track popping at the building corner / wall edge)
- **Measured Behavior:**
  - Before the corner (`fr 3480–3511`), the left wall is a clean `9.8 m × 1.9 m` `WALL` (`ang = 88°`, `cx = -5.1 m`).
  - Right at the building edge (`fr 3544–3680`), the visible facade shortens to a `1.0–2.9 m` oblique corner (`ang = 45°`, `cx = -5.2 to -7.1 m`, `solidity = 0.42`, `d_ctr = 5.2–6.7 m`).
  - Because the corner stub drops below the current `WALL` length threshold, it leaks into `S*` (`S11405`) at `x = -5.2 to -7.0 m`.
- **Classifier Takeaway:** An oblique (`45°`) or short corner cluster sitting **outside the `2.2 m` gate** (`d_ctr >= 4.0 m`) directly adjacent to a `WALL`/`BUILDING` boundary (with solid behind-object shadow) must be absorbed into `BUILDING`/`WALL` and suppressed from spawning `S*`, while the open side alley beside it remains `ZONE_DRIVABLE_ROAD`.

### Scenario 3 — Isolated Light Poles / Roadside Junk (`W3: Event #7 → Brake #8`)
- **Time / Frames:** `04:24.0 – 05:10.6` | Radar `5275–6207` | Camera `7899–9298`
- **Watch IDs:** `S12134`, `S12193`, `S11232` (poles — tracked correctly, but late), `S12155` (roadside junk on left — tracked correctly)
- **Measured Behavior:**
  - `POLE_EXEMPT` median detection range was **`y = 8.2 m`** (`P10 = 3.8 m`), explaining why poles only appeared very close to the car.
  - **Root cause:** At mid-range (`12–35 m`), bright metallic cells (`snr >= 6 dB`) are already strong (`max_snr P50 = +10.8 dB`, `max_lo P50 = 6.15`), but their `hits/cell` is lower (`P50 = 1.97` vs `2.75` at `2–12 m`) because azimuth beam spread distributes hits across adjacent `0.5 m` cells.
- **Classifier Takeaway:** Add a **range-adaptive `POLE_EXEMPT` rescue** for `y > 12 m` (slightly lower `log_odds` threshold `>= 3.8` when `snr_mean >= 7.5 dB` and `snr_var < 6.5 dB²`) so metallic poles are rescued at `15–25 m` instead of `8 m`.

### Scenario 4 — Dense & Sparse Foliage / Trees (`W4: Event #9 → Brake #10` & `W5: Event #11 → Brake #12`)
- **Time / Frames:**
  - **W4:** `07:48.5 – 08:14.8` | Radar `9365–9891` | Camera `14040–14830` (Foliage left + overhead, Wall ~6 m right; `W2642`)
  - **W5 (Golden Foliage Scene — Test Track):** `08:59.3 – 10:39.3` | Radar `10781–12782` | Camera `16166–19170` (`B666`, `W3037`, `W3047`, `W3099–W3107`, `S1458`, `W3339`, `B768`, `W3577`, `W3581`, `B788`, `W3653`)
  - **Pinpointed Sparse-Tree Blind Spot:** Camera `16706–16748` → Radar `11140–11168`
- **Asymmetric Safety Rule (Locked):** Foliage classified as `WALL` is acceptable; a real `WALL` misclassified as foliage is **NOT** acceptable.

| Measured Region | Occupied Cells (P50) | Log-Odds (P50) | Hits/Cell (P50) | Excess SNR (P50) | Root-Cause Finding |
| :--- | ---: | ---: | ---: | ---: | :--- |
| **W4 Right Wall** (`x ∈ [1.5, 9] m`) | 102.0 | **3.85** | **3.28** | +3.3 dB | Solid wall — clean `WALL`. |
| **W4 Left Dense Foliage** (`x ∈ [-9, -1.5] m`) | 72.0 | 3.39 | 2.43 | +4.1 dB | Only triggered when very dense (`W2642`). |
| **W5 Golden Track Left / Right Trees** | 63.0 / 36.0 | 3.67 / 3.25 | 2.55 / 2.24 | +3.0 / +1.9 dB | Dense zones hit `WALL`, sparse zones missed. |
| **W5 Sparse-Tree Gap (`cam 16706–16748`, `lo >= 1.0`)** | **35.0** (only 7 at `lo>=3.5`) | **1.85** (P10: 1.12) | **1.56** (P10: 0.83) | **+0.05 dB** | Visible in DOGMa along `x ≈ -4.25 m`, but **blindfolded** before `SceneStructureAnalyzer`! |

- **Two-Part Root Cause Found in `occupancy_grid.py`:**
  1. **Line 270 (`occ_mask = (log_odds >= 2.0) & (hits >= 2.2)`):** Sparse trees have median `log_odds = 1.85` and `hits = 1.56`, so ~70% of cells visible in DOGMa never enter `SceneStructureAnalyzer`.
  2. **Line 298 (`obstacle_cand_mask = occ_mask & (~overhead_mask) & (~foliage_mask)`):** Cells already detected as `CLUTTER_FOLIAGE` by micro-Doppler / SNR speckle were **stripped out** before `SceneStructureAnalyzer` ran!
- **Classifier Fix:** Pass a dedicated `foliage_cand_mask` (`foliage_mask` OR outer-corridor `(log_odds >= 1.2) & (hits >= 1.2) & (snr_mean <= 4.5)`) into `SceneStructureAnalyzer` with a wider porous CCL (`dy_rad=4, dx_rad=3`, bridging `2.0 m` gaps) to emit `FOLIAGE_CURB` (`F*`), while keeping `WALL`/`BUILDING` strictly on solid `obstacle_cand_mask` (`log_odds >= 2.0, hits >= 2.2`).

### Scenario 5 — Parked Shoulder Car + Tall Coconut Trees (`W9: Event #25 → Brake #26`)
- **Time / Frames:** `25:57.2 – 26:02.3` | Radar `31131–31240` | Camera `46725–46889`
- **Watch IDs:** `S11721` (parked car on left lane — `HARD_GUARD`, correct), `W9818`, `W9819`, `W9840` (tall coconut trees on right)

| Measured Region | Log-Odds (P50) | Hits/Cell (P50) | Excess SNR (P50 / P90) | Solidity | Finding |
| :--- | ---: | ---: | ---: | ---: | :--- |
| **Parked Shoulder Car** (`x ∈ [-3.5, 0.5] m`) | **4.64** | **4.19** | +1.9 / +4.8 dB | **0.71** | Compact, dense, high-persistence body (`d_ctr = 1.7 m`) → safely protected as `HARD_GUARD` / `ROAD_OBJECT` while ego swerves right. |
| **Right Coconut Trees** (`x ∈ [2.5, 9.0] m`) | **2.95** | **2.25** | +1.1 / +5.7 dB | **0.37–0.45** | Matches the exact `FOLIAGE_CURB` band (`lo 1.85–3.40`, `hits 1.5–2.5`, `solidity < 0.45`) seen across W2, W4, and W5! |

### Scenario 6 — Overhead Gantry / Arch (`W_GANTRY` — Deferred / Low Data)
- **Watch IDs:** `W4700`, `W4725` (small truss pipe/cable gantry between them), `S16688` (large overhead wall / underpass)
- **Observation:** Small truss gantry produces only faint DOGMa returns and **zero false tracker detections** (desirable for FCW); large overhead wall triggered `S16688`. Marked **`DEFERRED_LOW_DATA`** in the manifest so we don't overfit overhead Z-gating until more highway gantry/overpass drives are captured.

### Scenario 7 — Perpendicular Crossing Pedestrians (`W8` + `1494–1506 s` + Golden Case `S14373`)
- **Located Windows in `session_20261216_165154.mcap`:**
  - **Group A (W8, `1448.2–1454.5 s`, `radar_fr 28964–29089`):** `S11051`, `S11062`, `S11069` — close crossing pedestrians protected as `HARD_GUARD`, stayed `S*`.
  - **Group B (`1494.0–1505.7 s`, `radar_fr 29879–30114`):** `W9404` (crossing pedestrians while ego almost stationary smeared into a `WALL`!) + `S11327`, `S11329`, `S11339` (`~1.2 m/s` crossing, stayed `S*`).
  - **Golden Case (`1922.6–1925.4 s`, `radar_fr 38452–38508`, `57 frames / 2.8 s`):** **`S14373`** — pedestrian walking perpendicular across the road at **`2.1 m/s`**, yet stayed Static `S*` the entire time.
- **Root-Cause Diagnosis (`occupancy_grid.py` lines 449–456):**
  1. **Zero-Doppler Starvation After Promotion:** Even when `disp_total >= 1.2 m` fires `promotions.append(...)`, the perpendicular pedestrian has `vr ≈ 0`, so the newly born `D*` track receives zero `MOTION_MOVING` points on subsequent frames and dies immediately, while `S*` remains alive in DOGMa.
  2. **DOGMa Smear → False `WALL` (`W9404`):** When a person walks laterally across the road, slow log-odds decay leaves a trailing wake of occupied cells (`major_size` stretches `> 3.5 m`), which both disables the `st.major_size < 3.5` promotion check AND tricks `SceneStructureAnalyzer` into calling the wake a `WALL` (`W9404`).
- **Fix Target:**
  1. Never classify a transverse (road-crossing) low-hit/decaying wake inside `|x| <= 4 m` as a `WALL`.
  2. Allow promoted crossing `D*` tracks (`is_promoted_crossing`) to associate near-zero-Doppler points inside their predicted Mahalanobis gate and suppress the underlying `S*` duplicate.

### Scenario 8 — Standstill → Creep → Smooth → Stop (`W11: Event #29 → Brake #31`)
- **Time / Frames:** `33:57.4 – 34:33.8` (`36.4 s`, `730 frames`) | Radar `40741–41470` | Camera `61157–62250`
- **Ego Speed Profile:** `0.00 m/s` (ZUPT: `63 fr`) → Creep `< 2.5 m/s` (`312 fr`) → Smooth up to `6.24 m/s` (`22.4 km/h`, `355 fr`) → Full Stop, with oncoming vehicles in the opposite lane.
- **Measured Surrounding Clutter:**
  - **Left (Wall occluded by coconut trees + poles):** `lo P50 = 3.23`, `hits P50 = 2.70`, `snr P50 = +1.6 dB`
  - **Right (Walls behind dense foliage):** `lo P50 = 2.74`, `hits P50 = 2.04`, `snr P50 = +2.6 dB`
- **Role in Scorecard:** Mixed-clutter + ZUPT/creep/smooth ego-transition guard ensuring oncoming `D*` vehicles remain unaffected while surrounding foliage/wall clutter stays suppressed.

---

## 6. Consolidated Empirical Feature Separation (All 8 Scenarios)

| Ground-Truth Class | Observed `log_odds` (P50) | Observed `hits/cell` (P50) | Observed `excess_snr` (P50) | Observed `solidity` |
| :--- | ---: | ---: | ---: | ---: |
| **Parked Car (`ROAD_OBJECT` / `HARD_GUARD`)** | **4.64** | **4.19** | +1.9 dB (P90: +4.8) | **0.71** |
| **Solid Masonry Wall (`WALL` / `BUILDING`)** | **3.85 – 4.35** | **3.28 – 5.46** | +3.3 – +7.5 dB | **0.42 – 0.51** |
| **Metallic Pole (`POLE_EXEMPT`)** | **6.15 – 7.72** (peak) | 1.97 (mid) / 2.75 (near) | **+10.8 – +13.4 dB** (peak) | ~0.39 (compact `<= 1 m`) |
| **Foliage / Trees (`FOLIAGE_CURB`)** | **1.85 – 3.40** | **1.56 – 2.55** | **+0.05 – +4.1 dB** | **0.37 – 0.45** |

---

## 7. Stage A Calibration Results & Single-Owner `D* ↔ S*` Arbitration (2026-12-17)

1. **Plan `#132C Part 2` Calibrated Classifier ([`scene_classifier_scorecard.json`](../../reports/phase2_benchmarks/scene_classifier_scorecard.json)):**
   - Achieved **`11/11` scenario pass** across `session_20261216_165154` + cross-validation on `session_20261209_172815`: added dedicated `FOLIAGE_CURB` (`F*`), `S11405` building-corner absorption, mid-range (`>= 12 m`) `POLE_EXEMPT` rescue, `W9404` crossing-wake guard, `S14373` crossing-VRU promotion, and OBB overlap deduplication across Python & C++17.
2. **Part A Zero-Overlap + DOGMa Static Dominance Arbitration:**
   - Moving `D*` footprints (`world_spd >= 1.50 m/s`, or `>= 0.65 m/s` compact `VRU`) claim low-Doppler points inside their OBB, carve DOGMa cells, and suppress overlapping `S*` / `ROAD_OBJECT` / `HARD_GUARD` boxes with full OBB exclusion.
   - Tightened `S* → D*` promotion (`ego <= 3.5 m/s`, `1.5–22 m`, `ZONE_DRIVABLE_ROAD`, lateral-dominant `|disp_x| >= 1.15 |disp_y|`) and added `classify_static_overlap` + active DOGMa Static Dominance Pruning in GTRACK so DOGMa / SceneAnalyzer / `S*` always prevail whenever static vs. dynamic motion is ambiguous.
   - **Full 43,150-Frame Verification (`session_20261216_165154`):** Static-only `D*` frames dropped **`15,959 → 362` (−97.7%)**, pure-static `D*` TIDs dropped **`571 → 51` (−91.1%)**, `D*↔S*` overlaps dropped **`3,458 → 260` (−92.5%)**, and `D*↔SceneAnalyzer` overlaps dropped **`13,124 → 2,210` (−83.2%)**.
