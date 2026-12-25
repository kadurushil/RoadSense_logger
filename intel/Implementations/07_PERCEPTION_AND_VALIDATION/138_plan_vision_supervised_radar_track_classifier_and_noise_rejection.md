# Plan #138: Vision-Supervised Probabilistic Radar Track Classifier & Noise Rejection (Stage B)

> **Document Purpose:** End-to-end data science & systems engineering plan to implement **Cross-Modal Weak Supervision (YOLO26 Vision → Radar Student)** in RoadSense's Dual-Path Perception Engine.  
> **Primary Objective:** Reliably classify **noisy/ghost radar tracks as `NOISE`** so unnecessary reflections never enter `/radar/custom_tracks`, while achieving `~90%+` semantic accuracy separating `CAR`, `TRUCK_BUS`, `TWO_WHEELER`, `PEDESTRIAN`, and static road structures.  
> **Mirrored Workspace Path:** `intel/Implementations/07_PERCEPTION_AND_VALIDATION/138_plan_vision_supervised_radar_track_classifier_and_noise_rejection.md`  
> **Target Runtime Budget:** `< 25 µs/frame` in zero-heap C++17 (PC `radar_perception.dll` & Android NDK `libradar_perception.so`) with zero external ML framework dependencies.  
> **Available Dataset Ready Today:** **18 YOLO26 Vision-matched sessions** (`~700 MB` of synchronized 2D/3D Vision tracks across Oct–Dec 2026 in `tools/vision/output/json/`).

---

## 1. Goal Description & Architectural Philosophy

Today, RoadSense already implements **Stage A**:
- First-principles tracking (`GtrackDynamicTracker`: 6D IMM-EKF + Polar Mahalanobis gating + DOGMa occupancy grid).
- Hand-calibrated structural heuristics (`scene_structure_profile.json`) that carve `WALL`, `BUILDING`, `FOLIAGE_CURB`, and `POLE_EXEMPT`.
- Offline YOLO-to-Radar point-cloud profiling (`tools/radar_characterization/vision_radar_profiler.py`), which mines `class_x_range_priors_lut` into `radar_sensor_profile.json` — **but that mined knowledge is not yet used live inside the tracker**.

**What Stage B Adds (Vision-as-Eyes Paradigm):**
Use our automated YOLO26 Vision pipeline as the offline **"Teacher"** across hours of recorded driving to auto-label thousands of **tracked radar objects** (both genuine road users and hard-negative ghost/reflection tracks). Train an interpretable, ultra-fast **Two-Head Probabilistic Track Classifier** that runs **radar-only** at runtime:

1. **Head 1 (Primary Goal — Conservative Noise / Ghost Gate):** Outputs a temporally smoothed calibrated probability $P_{\text{real}} \in [0, 1]$ (vs. $P_{\text{noise}} = 1 - P_{\text{real}}$) answering: *"Is this **track** a genuine physical road object, or a reflection/multipath/sidelobe/clutter ghost?"* — **never deletes raw points** and only vetoes tracks when $P_{\text{real}}$ is very low (e.g., `< 0.15–0.25`, i.e., `>= 75–85%` certain it is noise) so legitimate targets are never thrown away.
2. **Head 2 (Secondary Goal — 4-Class Dynamic + Static Semantic Classifier):** Given a real object, upgrades dynamic tracks into **`CAR`, `TRUCK_BUS`, `TWO_WHEELER`, `PEDESTRIAN`** (while keeping `PARKED_VEHICLE`, `STATIC_HAZARD`, `POLE`, `WALL_BARRIER`) with `class_confidence_pct`, enabling **automated per-session self-validation against YOLO26 Vision tracks**.

```mermaid
flowchart LR
    subgraph OFFLINE["OFFLINE: Automated Vision-to-Radar Teacher (18+ Drives)"]
        V["YOLO26 Vision Tracks\n(2D BBox + 3D IPM + Class)"] --> MATCH["Dual-Domain Track Matcher\n(FOV-Aware + Occlusion-Aware)"]
        R["Custom Tracker Replay\n(D* & S* + 45-Feature Buffer)"] --> MATCH
        DOG["DOGMa Structures\n(WALL / BLDG / FOLIAGE / POLE)"] --> MATCH
        MATCH --> DS["Labeled Track-Frame Dataset\n(CAR, TRUCK, 2W, PED,\nSTRUCT, HARD_NOISE, IGNORE)"]
        DS --> EDA["Phase 1: Feature Selection\n& Cross-DSP Drift Audit\n(47 -> Top 18-22 Features)"]
        EDA --> TRN["Phase 2: Session-Grouped CV\n(Naive Bayes vs LogReg vs\nShallow Depth-4 GBDT)"]
        TRN --> JSON["radar_track_classifier.json\n(< 30 KB, Versioned)"]
    end

    subgraph ONLINE["ONLINE: Radar-Only 20 Hz Runtime (Python & C++17/Android)"]
        JSON --> INF["TrackClassifier\n(< 25 us/fr, Zero-Heap)"]
        S2B["Stage 2B (D*) & 2A-3 (S*)\nPer-Slot Feature Ring Buffer"] --> INF
        INF --> SMOOTH["Recursive Bayesian\nLog-Odds Track Smoother"]
        SMOOTH --> S2D["Stage 2D TrackPromotionGate\nNoise Veto + Hard Safety Shield\n+ Fine Semantic Class"]
        S2D --> OUT["/radar/custom_tracks\n(Clean, Low-FP ADAS Objects)"]
    end
```

---

## 2. Industry-Standard Feature Taxonomy (The Complete Data-Science Parameter Space)

In Tier-1 automotive radar perception (Continental ARS430/540, Bosch MRR/LRR, Aptiv FLR4, Scheiner/Schumann radar classification literature), single-frame raw SNR overlaps heavily across classes (we already observed `60.5–62.3 dB` P50 RCS across `person`, `2W`, `car`, and `truck_bus` at `0–15 m`). Separation — especially **Real Target vs. Reflection Ghost** — comes from combining **7 orthogonal feature families (47 candidate features)** accumulated over each track's history:

### Family A — Amplitude, RCS & Signal Scintillation (8 features)
| # | Feature Name | Formula / Definition | Why It Separates Targets vs. Noise |
| :---: | :--- | :--- | :--- |
| 1 | `excess_snr_mean_db` | Mean range-CFAR & azimuth-gain compensated SNR | Range/angle-invariant reflectivity (metal `> +3 dB` vs. diffuse clutter `< 0 dB`). |
| 2 | `excess_snr_max_db` | Peak point excess SNR inside track | Captures specular metallic bumpers, license plates, poles. |
| 3 | `rcs_proxy_p50_db` | Median $\text{SNR} + 40\log_{10}R - 2G(\theta)$ | Separates heavy vehicles (`truck_bus`) from `pedestrian`/weak ghosts. |
| 4 | `rcs_proxy_p90_db` | 90th percentile RCS proxy across cluster | Robust upper envelope for multi-scatterer vehicles. |
| 5 | `snr_spatial_std_db` | Std-dev of SNR across points in same frame | Vehicles have bright+dim multi-scatterer spread; single-mode ghosts are narrow. |
| 6 | **`snr_temporal_std_db`** | **Frame-to-frame SNR std over last $W$ frames** | **Key Swerling scintillation feature:** swaying foliage & multipath bounces flicker wildly (`> 3.5 dB`); solid vehicles vary smoothly. |
| 7 | `snr_range_slope` | $\text{Cov}(R, \text{SNR}) / \text{Var}(R)$ over track history | Real approaching targets follow smooth monotonic SNR-vs-range curves; multipath ghosts jump discontinuously. |
| 8 | `snr_above_bg_margin_db` | `track_excess_snr_mean` minus rolling 200-frame (`10 s`) **median** `excess_snr` of all static background points *(median, not mean, so one bright truck doesn't skew the baseline)* | **DSP-gain-invariant** brightness feature (if new firmware shifts RX gain `44 → 38 dB`, both track and scene median shift together so the margin stays flat). |

### Family B — Point Cardinality, Spread & PCA Shape (9 features)
| # | Feature Name | Formula / Definition | Why It Separates Targets vs. Noise |
| :---: | :--- | :--- | :--- |
| 9 | `num_points_mean` | Rolling mean points allocated to track | Trucks (`4–6`) > Cars (`2–5`) > 2W/Ped (`1–3`) > random specks (`1`). |
| 10 | `num_points_max` | Max points observed in any frame of track | Distinguishes extended vehicles from point ghosts. |
| 11 | `num_points_std` | Temporal variability of point count | Real vehicles have smooth point-count trajectories; flickering clutter jumps `0 ↔ 3`. |
| 12 | **`num_points_range_norm`** | `num_points / expected_car_pts(R)` | **Range-invariant cardinality:** prevents a 2-pt car at `40 m` from looking like a 2-pt speck at `8 m`. |
| 13 | `major_size_m` | Oriented bounding box major axis (EMA) | Primary physical length (`truck > 5 m`, `car 2.5–5 m`, `2W/ped < 2 m`). |
| 14 | `minor_size_m` | Oriented bounding box minor axis (EMA) | Physical width (`wall/car` vs. narrow `pole/2W`). |
| 15 | `area_m2` & `aspect_ratio` | $L_{\text{maj}} \cdot L_{\text{min}}$ and $L_{\text{maj}} / \max(L_{\text{min}}, 0.2)$ | Walls have extreme elongation (`> 4.5`); compact vehicles sit at `1.3–3.0`. |
| 16 | `point_density` | `num_points / max(area_m2, 0.25)` | Dense metallic vehicles vs. sparse porous foliage. |
| 17 | **`ori_vel_align_deg`** | Angle between PCA major axis and velocity vector | Real moving cars/trucks align with travel direction (`0–20°`); sidelobe/wall smear ghosts align with azimuth arcs or walls! |

### Family C — Kinematics, Micro-Doppler & Physics Consistency (9 features — *#1 Ghost Killer*)
| # | Feature Name | Formula / Definition | Why It Separates Targets vs. Noise |
| :---: | :--- | :--- | :--- |
| 18 | `world_speed_mps` | $\|\mathbf{v}_{\text{world}}\|$ | Separates `pedestrian` (`0.5–2.2 m/s`) from `car/truck/2W` (`> 3 m/s`) and stationary clutter. |
| 19 | `world_speed_std_mps` | Temporal speed jitter over last $W$ frames | Real vehicles have smooth inertia; ghosts jump wildly in speed. |
| 20 | `accel_mag_mps2` | IMM-EKF acceleration magnitude $\|\mathbf{a}\|$ | Real road users stay `< 6 m/s²`; teleporting multipath ghosts spike `> 10 m/s²`. |
| 21 | **`radial_vel_spread_mps`** | **Intra-cluster Doppler std $\sigma_{v_r}$ (micro-Doppler!)** | **Industry gold standard:** Walking pedestrians (arm/leg swing) have broad $\sigma_{v_r} \approx 0.4–1.2\text{ m/s}$; wheels show moderate spread; rigid walls/poles have $\sigma_{v_r} \approx 0$. |
| 22 | **`doppler_geom_err_mps`** | $|\Delta R_{\text{meas}} - \int v_r\,dt| / \Delta t$ | **#1 physical law against sidelobe & BPM ghosts!** Real targets' range change *must* match integrated radial Doppler; angle-FFT sidelobes and BPM ghosts fail this law. |
| 23 | `world_displacement_m` | Net Euclidean displacement since track birth | Separates truly traveling objects from oscillating stationary clutter. |
| 24 | **`straightness_ratio`** | `net_displacement / cumulative_path_length` | Real vehicles move along smooth paths (`0.85–1.0`); random-walk noise blobs score `< 0.50`. |
| 25 | `lat_to_lon_vel_ratio` | $|v_{x,\text{world}}| / \max(|v_{y,\text{world}}|, 0.3)$ | Catches unphysical pure-lateral-flying ghost artifacts. |
| 26 | `bpm_alias_prox_mps` | $\min(|v_r \pm 15.18|, |v_r \pm 7.59|)$ | Flags tracks sitting near AWR1843 BPM/DDM velocity folding boundaries. |

### Family D — Track Lifecycle & EKF Innovation Quality (6 features)
| # | Feature Name | Formula / Definition | Why It Separates Targets vs. Noise |
| :---: | :--- | :--- | :--- |
| 27 | `age_frames` & `hits` | Total lifetime and hit count | Persistent real objects vs. transient 3–6 frame clutter bursts. |
| 28 | `hit_rate` | `hits / max(age_frames, 1)` | Continuous visibility vs. intermittent flickering ghosts. |
| 29 | `miss_streak_max` | Longest consecutive missed-frame streak | Distinguishes steady reflectors from sporadic multipath flashes. |
| 30 | **`ekf_nis_mean`** | **Mean Normalized Innovation Squared (Mahalanobis $\chi^2$)** | Real vehicles follow CV/CA physics (`NIS ≈ 1–3`); jumping multipath ghosts produce massive EKF innovation residuals (`> 8`). |
| 31 | `ekf_nis_max` | Peak NIS spike in recent window | Catches sudden ghost jumps/swaps. |
| 32 | `imm_ca_prob_mean` | IMM Constant-Acceleration mode weight $\mu_{\text{CA}}$ | Smooth cruising vehicles keep low $\mu_{\text{CA}}$; jittering noise triggers constant acceleration switching. |

### Family E — Viewing Geometry & Elevation (5 features)
| # | Feature Name | Formula / Definition | Why It Separates Targets vs. Noise |
| :---: | :--- | :--- | :--- |
| 33 | `range_m` | Radial distance $R$ | Critical conditioning variable (everything scales with $R$!). |
| 34 | `abs_azimuth_deg` | $|\theta|$ off boresight | Edge angles (`> 35°`) carry higher sidelobe & wall-ghost risk. |
| 35 | `z_trusted_mean_m` | Median `z_up` (only when `z_trust >= 0.35`, else `NaN`) | Separates overhead gantries (`> 3.5 m`), tall trucks (`1.5–3 m`), cars (`0.4–1.5 m`), ground specks (`~0 m`). |
| 36 | `z_trusted_std_m` | Vertical spread of trusted `z_up` | Tall extended vehicles (`truck_bus`) vs. flat ground reflections. |
| 37 | `z_trust_frac` | Fraction of points with reliable `Z` | Tells the tree whether to rely on `z_trusted_*` or ignore it. |

### Family F — Multipath & Relational Multi-Target Context (5 features)
| # | Feature Name | Formula / Definition | Why It Separates Targets vs. Noise |
| :---: | :--- | :--- | :--- |
| 38 | `multipath_tag_frac` | Fraction of track points carrying any Stage 1 multipath tag | Continuous multipath suspicion score instead of brittle binary delete. |
| 39 | **`brighter_same_range_dsnr_db`** | Max `(SNR_other - SNR_self)` among reflectors within `ΔR <= 1.0 m, Δvr <= 0.5 m/s, Δθ >= 8°` | **Continuous azimuth sidelobe detector!** Directly catches `-13.2 dB` unwindowed angle-FFT sidelobes at `±30–36°`. |
| 40 | **`behind_bright_target_score`** | Strength of any brighter track `1–7 m` radially *in front* along same azimuth (`Δθ <= 5°`) | **Continuous double-bounce / trailing-wake detector!** |
| 41 | `dist_to_nearest_wall_m` | Distance to closest DOGMa `WALL`/`BUILDING` boundary | Ghosts cluster tightly along and just outside wall lines. |
| 42 | `mirror_wall_score` | Symmetry match with a real track reflected across nearest wall | Catches mirror-wall multipath ghosts cleanly. |

### Family G — DOGMa Static Grid & Road Corridor Context (5 features)
| # | Feature Name | Formula / Definition | Why It Separates Targets vs. Noise |
| :---: | :--- | :--- | :--- |
| 43 | `scene_zone` | `DRIVABLE_ROAD (0)`, `ROAD_BOUNDARY (1)`, `BEYOND_STRUCTURE (2)` | Strong contextual prior (real vehicles live mostly in zone `0`). |
| 44 | `d_lat_road_center_m` | Lateral distance to curved ego centerline $x_c(y)$ | Distinguishes in-lane/adjacent traffic from far-off roadside clutter. |
| 45 | `dogma_log_odds_under` & `dogma_hits_under` | Mean DOGMa occupancy & hits underneath the track | Distinguishes moving cars (`log_odds ≈ 0` carved road) from static-wall-spawned dynamic ghosts (`log_odds > 4`)! |
| 46 | `dogma_foliage_frac_under` | Fraction of footprint cells flagged `CLUTTER_FOLIAGE` | Catches swaying-tree ghost tracks directly. |
| 47 | `behind_free_space_frac` | Ray-carved free-space ratio behind footprint | Isolated vehicles/poles vs. solid continuous buildings/walls. |

---

## 3. Critical Data-Science Safeguards (Preventing Garbage-In / Garbage-Out)

### 3.1 Occlusion-Aware & FOV-Aware Auto-Labeling Protocol
> [!WARNING]
> **Never blindly label every YOLO-unmatched radar track as `NOISE`!** Camera HFOV (`~65°`) is narrower than Radar FOV (`±55° = 110°`), YOLO does not detect concrete walls/poles/barricades, and distant vehicles (`> 40 m`) can be occluded behind closer trucks.

We enforce a strict **4-Bucket Auto-Labeling Protocol** in Phase 0:
1. **Verified Road-User Positives (`CAR`, `TRUCK_BUS`, `TWO_WHEELER`, `PEDESTRIAN`):**
   - Radar track is inside `compute_reliable_camera_fov_mask()` (shrunk `5%` inward from image border).
   - Matched to a high-confidence (`>= 0.40`) YOLO26 track via dual-domain 2D tri-anchor frustum + quadratic range gate on **`>= 50%` of its in-FOV frames** (and `>= 3` matched frames).
   - Ground-truth class = majority YOLO class over matched frames.
2. **Verified Static Infrastructure (`WALL_BUILDING`, `FOLIAGE`, `POLE`):**
   - Unmatched static `S*` track overlapping confirmed DOGMa `WALL`/`BUILDING`, `FOLIAGE_CURB`, or `POLE_EXEMPT` (plus ground-truth boxes from `scenario_manifest_20261216_165154.json`).
3. **Clean Hard-Negative `NOISE / GHOST`:**
   - **Dynamic ghosts:** Unmatched `D*` track strictly inside reliable camera FOV (`R <= 40 m`, `> 5%` away from image border), with **zero** YOLO boxes within expanded frustum padding (`+25%` width, `±6 m` range) AND **not occluded** behind any closer YOLO box (ray-occluder check: no closer YOLO bbox covers the projected `(u, v)` pixel!).
   - **Floating static specks:** Unmatched `S*` track strictly on open in-FOV asphalt (`R <= 30 m`, `ZONE_DRIVABLE_ROAD`, no YOLO box, no DOGMa wall/pole/building).
4. **Masked `IGNORE` (Excluded from Training Loss):**
   - All out-of-camera-FOV tracks, all FOV-border tracks, all unmatched tracks at `R > 40 m`, and any track whose projected pixel falls behind a closer YOLO bounding box (possible occlusion).

### 3.2 Strict Session-Grouped Cross-Validation (Zero Leakage!)
> [!IMPORTANT]
> **Never random-split frames of the same drive!** Consecutive 50 ms frames of the same car are nearly identical — random frame splits cause massive data leakage and fake `99.9%` AUC.

We partition our **18 Vision-matched sessions** strictly at the **whole-session level**:
- **Training Pool (13 sessions):** Oct–Nov 2026 + Dec 23 drives (`1006`, `1012`, `1021`, `1023`, `1030`, `1117`, `1120`, `1124`×2, `1223`×3, `1224_113828`).
- **Validation Pool (3 sessions — hyperparameter & threshold tuning):** `20261209_172815`, `20261216_165154` (includes our `11/11` scene scorecard!), `20261217_170854`.
- **Locked Holdout Test Pool (2 sessions — NEVER touched during tuning!):**
  - `20261218_143022` (same DSP `MSS 1.0.0`, 36k frames — measures true unseen-drive generalization).
  - `20261224_114349_DSP_Z_FIX` (new DSP `MSS 1.1.0` — explicitly stress-tests **cross-DSP robustness**!).

### 3.3 Four-Layer Anti-False-Negative Safeguard (Never Throw Away Real Targets!)
Because in ADAS a **False Negative** (suppressing a real car or pedestrian) is far worse than a **False Positive** (keeping one extra ghost box), Stage B enforces **4 stacked safeguards**:

1. **Track-Level Only — Raw Points Are Never Deleted:** Stage B operates strictly on **tracked objects** inside Stage 2D (`TrackPromotionGate`), never on raw TLV 1 points. Every raw detection still enters Stage 2A DOGMa and Stage 2B IMM-EKF untouched.
2. **Cost-Sensitive Training (`4:1` FN Penalty):** During Phase 2 training, misclassifying a real YOLO-confirmed vehicle/VRU as `NOISE` carries **`4×` higher loss weight** (`class_weight = {REAL: 4.0, NOISE: 1.0}`), biasing the model to err on the side of keeping real targets.
3. **Conservative Operating Threshold ($\tau_{\text{real}} \in [0.15, 0.25]$, NOT `0.50`) + Temporal Hysteresis:**
   - A track is suppressed **only** when the classifier is `>= 75%–85%` confident it is noise ($P_{\text{real}} < \tau_{\text{real}}$), tuned on the Validation Pareto curve under a **hard cap of `<= 1.0 pt` Vision recall loss** (and `0.0%` loss on `IN_PATH` targets).
   - Raw per-frame logits $\ell_t = \log\frac{P_{\text{real}, t}}{1 - P_{\text{real}, t}}$ are smoothed per `tid` via EMA (`L_t = 0.70 * L_{t-1} + 0.30 * l_t`) and require **`>= 3` frames** before vetoing — so a single noisy frame never drops a real car.
4. **Hard Physical Safety Interlock (`IN_PATH` + `HARD_GUARD` Immunity):** Any track inside **`IN_PATH` (`d_lat <= 1.8 m`)** with strong metallic return (`excess_snr >= 4.0 dB`) or overlapping `HARD_GUARD` is **physically immune to Stage B veto** (its `p_real_pct` is logged for diagnostics, never deleted).

---

## 4. Locked User Decisions (Confirmed 2026-12-25)

1. **Offline Training Dependencies (Approved):** Install `scikit-learn` and `lightgbm` (plus any needed EDA helpers) in `roadsense-mcap` for offline Phase 1–2 training & feature selection; keep **100% of runtime inference zero-dependency pure NumPy & C++17**.
2. **Noise-Gate Scope (Locked — Trust DOGMa):** Keep DOGMa's proven `WALL`/`BUILDING`/`FOLIAGE_CURB` geometric veto **100% intact**. Stage B Head 1 operates strictly as a **complementary layer** targeting remaining unmatched Dynamic `D*` ghosts and floating in-road `S*` noise specks.
3. **4 Finer Dynamic Classes + Per-Session YOLO Self-Validation (Locked):** Upgrade dynamic tracks into **`CAR`, `TRUCK_BUS`, `TWO_WHEELER`, `PEDESTRIAN`** (keeping `PARKED_VEHICLE`, `STATIC_HAZARD`, `POLE`, `WALL_BARRIER`) plus `p_real_pct` (`0–100`) on every track, and add an automated **Per-Session YOLO Self-Validation Scorecard** (confusion matrix, per-class Precision/Recall/F1, and Noise-Veto audit) to score how well the radar classifier performed on every Vision-equipped drive.

---

## 5. Step-by-Step Phase-Wise Implementation Plan

### Phase 0 — Track Feature Telemetry & Vision Auto-Labeling Dataset Builder *(Est. 1–2 days)*
**Goal:** Mine our 18 existing Vision-matched sessions into a clean, auditable, track-level labeled feature dataset (`~500k–1M` track-frame rows, `~50k+` unique tracks).

#### [NEW] `tools/radar_classifier/__init__.py`
Package root for the offline Stage B data-science pipeline (kept cleanly separate from real-time `tools/radar_perception_core/`).

#### [NEW] `tools/radar_classifier/feature_extractor.py`
- Computes all **47 candidate features (Families A–G)** for every active `D*` and `S*` track frame, maintaining a lightweight per-`tid` temporal ring buffer (`window = 10` frames) for `snr_temporal_std_db`, `snr_range_slope`, `world_speed_std_mps`, `straightness_ratio`, `ekf_nis_mean`, `doppler_geom_err_mps`, and `brighter_same_range_dsnr_db`.
- Includes an **explicit "Capture Mode" flag** when replaying (`include_tentative_tracks=True`, `disable_6b_veto=False`) so the dataset captures borderline real vehicles AND real ghosts that currently leak into `/radar/custom_tracks`!

#### [NEW] `tools/radar_classifier/dataset_builder.py`
- Replays all 18 Vision sessions via `RadarPerceptionEngine` (Python reference so full per-slot EKF NIS, point indices, and DOGMa grids are exposed cleanly).
- Runs the **4-Bucket Occlusion-Aware & FOV-Aware Auto-Labeler** (`CAR`, `TRUCK_BUS`, `TWO_WHEELER`, `PEDESTRIAN`, `WALL_BUILDING`, `FOLIAGE`, `POLE`, `HARD_NOISE_GHOST`, `IGNORE`).
- Outputs:
  - `reports/stage_b_dataset/track_features_v1.csv.gz` (or `.npz` + metadata JSON — zero `pyarrow` dependency required).
  - `reports/stage_b_dataset/dataset_audit_report.md` (class counts per session, occlusion-masked %, and 20 sample `HARD_NOISE_GHOST` timestamps so we can spot-check label purity directly in Foxglove!).

**Phase 0 Exit Gate:** Spot-check 15–20 auto-labeled `HARD_NOISE_GHOST` and `CAR`/`PEDESTRIAN` tracks in Foxglove (`20261218`) to verify **`>= 95%` auto-label cleanliness** before any training runs.

---

### Phase 1 — Data-Science EDA, Feature Importance & Cross-DSP Drift Audit *(Est. 1 day)*
**Goal:** Let the data tell us which of the 47 features actually separate `REAL` from `NOISE` and `CAR/TRUCK/2W/PED` — and ruthlessly drop noisy, redundant, or DSP-fragile features!

#### [NEW] `tools/radar_classifier/eda_feature_audit.py`
- Computes for every one of the 47 features:
  1. Single-feature ROC-AUC for **`REAL vs. HARD_NOISE_GHOST`** (stratified by `D*` vs `S*` and by range bin `0–15 m`, `15–30 m`, `30–50 m`).
  2. Mutual Information & Fisher separability across **`CAR`, `TRUCK_BUS`, `TWO_WHEELER`, `PEDESTRIAN`**.
  3. **Cross-DSP Stability Score (KS-statistic / PSI)** comparing `Dec 18 (MSS 1.0.0)` vs. `Dec 24 (MSS 1.1.0)` — automatically flags features that drift severely under firmware changes (e.g., raw absolute `hits` vs. relative `hit_rate`, raw `snr` vs. `snr_above_bg_margin_db`)!
  4. Collinearity pruning (`|r| > 0.90` pairs).
- Produces `reports/stage_b_eda/`:
  - Ranked feature importance table (`feature_ranking.md` & `.json`).
  - Diagnostic Matplotlib plots: Top-15 feature distributions (`REAL` vs. `NOISE` violin/hist overlays), correlation heatmap, and Cross-DSP drift bar chart.

**Phase 1 Exit Gate:** Lock the **Compact Production Feature Vector (`18–22` DSP-resilient features)** with user sign-off.

---

### Phase 2 — Offline Model Training, Session-Grouped CV & Portable Model Export *(Est. 1–2 days)*
**Goal:** Train, calibrate, and benchmark 3 model families under strict Leave-Sessions-Out CV, then export the winning zero-dependency portable JSON model.

#### [NEW] `tools/radar_classifier/train_classifier.py`
- Benchmarks 3 model families on the locked 18–22 features (using strict session split: 13 Train / 3 Val / 2 Locked Holdout):
  1. **Model A — Range-Stratified Gaussian / IQR Naive Bayes** (direct formalization of `class_x_range_priors_lut` + `NOISE` class).
  2. **Model B — L2-Regularized Logistic Regression** (linear baseline).
  3. **Model C — Compact Shallow GBDT (`16–32` trees, `max_depth = 4`, monotonic/regularized leaves)** — expected winner because it captures non-linear physics interactions (e.g., *high azimuth + low Doppler consistency + brighter same-range target = sidelobe ghost*) while handling missing `Z` (`NaN`) natively!
- Evaluates **Two-Head Architecture**:
  - **Head 1 (`is_real` binary probability):** Plots Precision-Recall & **Unmatched FP Reduction vs. Vision Recall** Pareto curve across noise thresholds $\tau_{\text{noise}} \in [0.3, 0.9]$ + temporal log-odds smoothing sweep.
  - **Head 2 (`class_id` 5-class probabilities):** Confusion matrix & macro-F1 across `CAR`, `TRUCK_BUS`, `TWO_WHEELER`, `PEDESTRIAN`, `STATIC_STRUCTURE`.
- Exports portable, human-readable JSON model (`< 30 KB`):
  - **`app/src/main/assets/radar_track_classifier.json`** (containing schema version, exact ordered feature list, tree node arrays `[feature_idx, threshold, left_child, right_child, leaf_value]`, calibration temperature, and operating thresholds).

**Phase 2 Exit Gate:** On locked unseen holdout `20261218` **and** cross-DSP holdout `20261224`:
- **Dynamic In-FOV Unmatched FP** reduced by **`>= 15–25 pts`** (e.g., `66% → < 45%`) while losing **`<= 2.0 pts`** Vision recall (or *gaining* recall once we relax the brittle `4-hit` gate and let Head 1 filter ghosts instead!).
- **Head 2 semantic accuracy** `>= 85–90%` on `VEHICLE` (`CAR`/`TRUCK`) vs. `VRU` (`2W`/`PED`).

---

### Phase 3 — Python Core Integration (Shadow Mode → Active Gate) & Foxglove A/B *(Est. 2 days)*
**Goal:** Wire the exact locked 18–22 features and zero-dependency evaluator into `tools/radar_perception_core/` and prove real-world gains in Foxglove Studio.

#### [MODIFY] `tools/radar_perception_core/tracking/gtrack_manager.py` & `grid/static_tracker.py`
- Add lightweight per-slot temporal accumulators (fixed-size scalars/EMAs — zero dynamic lists!) for any locked Phase 1 feature not already stored on `_DynamicSlot` / `_StaticTrackSlot` (specifically: `ekf_nis_ema`, `snr_var_ema`, `vel_spread_ema`, `cum_path_len_m`, `brighter_same_range_dsnr`, `behind_bright_score`).

#### [NEW] `tools/radar_perception_core/scene/track_classifier.py`
- Pure-Python/NumPy zero-ML-library tree & Bayesian log-odds evaluator (`TrackClassifier`) loading `radar_track_classifier.json`.
- Maintains per-`tid` smoothed log-odds `L_real` and smoothed class log-probabilities.
- Supports two clean runtime modes controlled by `Tuning`:
  - **`SHADOW` mode:** Annotates every track with `p_real_pct` and predicted semantic class without vetoing anything (for side-by-side Foxglove inspection!).
  - **`ACTIVE` mode:** Suppresses tracks with smoothed `p_real < tau_real` (except protected `IN_PATH` `HARD_GUARD` safety interlocks!) and updates `class_hint` + `class_confidence_pct`.

#### [MODIFY] `tools/radar_perception_core/scene/track_promoter.py`, `data_models.py` & `replay_benchmark.py`
- Invoke `TrackClassifier.score_and_filter()` inside `TrackPromotionGate.apply()`.
- Upgrade dynamic class outputs to `CAR`, `TRUCK_BUS`, `TWO_WHEELER`, `PEDESTRIAN` and expose `p_real_pct` in `TrackOutput` and Foxglove `/radar/custom_tracks` labels (e.g., `D42 CAR 91% [R:96%]` or in shadow mode `D88 GHOST? [R:14%]` so every rejected ghost is visually auditable!).
- Add **Per-Session YOLO Self-Validation Scorecard** (`tools/radar_classifier/yolo_self_validator.py` + hook in `replay_benchmark.py`): automatically grades every Vision-equipped session with a 4-class confusion matrix (`CAR`, `TRUCK_BUS`, `TWO_WHEELER`, `PEDESTRIAN`), per-class Precision/Recall/F1, and Noise-Veto `FP dropped` vs. `True Targets preserved` stats!

**Phase 3 Exit Gate:**
- Full `replay_benchmark.py` + YOLO Self-Validation Scorecard A/B on `20261209`, `20261216` (`11/11` scorecard still PASS!), `20261218`, and `20261224`.
- **Hard False-Negative Cap:** `<= 1.0 pt` overall Vision recall drop (`0.0%` loss on `IN_PATH` real targets) with `>= 15–25 pts` Dynamic FP reduction.
- Visual Foxglove check confirming zero real in-path cars/pedestrians suppressed and dramatic drop in floating ghost boxes.

---

### Phase 4 — Shared C++17 Core & Android NDK Parity Rollout *(Est. 2 days)*
**Goal:** Port the exact evaluator to zero-heap C++17 (`< 25 µs/frame`) and ship live on Android with bit-exact Python ↔ C++17 parity.

#### [MODIFY] `app/src/main/cpp/radar_perception_core/include/rpc_types.h`
- Add fixed-capacity `RpcClassifierModel` POD struct (e.g., `RPC_MAX_TREES = 32`, `RPC_MAX_NODES_PER_TREE = 31` for depth-4 trees → `~20 KB` static memory, **0 heap allocations!**).
- Add `int32_t p_real_pct;` to `RpcTrackOutput` (and optional fine class constants `RPC_CLASS_CAR`, `RPC_CLASS_TRUCK_BUS`, `RPC_CLASS_TWO_WHEELER`, `RPC_CLASS_PEDESTRIAN`).

#### [NEW] `app/src/main/cpp/radar_perception_core/src/scene/track_classifier.hpp` & `.cpp`
- Exact C++17 mirror of `track_classifier.py` (fixed-array tree traversal + per-`tid` log-odds smoother).

#### [MODIFY] `app/src/main/cpp/radar_perception_core/src/tracking/gtrack_manager.cpp`, `src/grid/static_tracker.cpp`, `src/scene/track_promoter.cpp`, `jni/jni_bridge.cpp`
- Mirror the exact per-slot scalar accumulators and wire JNI model unpacking from Kotlin.

#### [MODIFY] `app/src/main/java/com/bajajauto/roadsense/perception/RadarSensorProfileLoader.kt` & `RadarPerceptionNative.kt`
- Load `app/src/main/assets/radar_track_classifier.json` at startup and pass packed arrays into `nativeCreateEngine(...)` (with graceful fallback to Stage A rules if JSON is absent!).

**Phase 4 Exit Gate:**
- Rebuild `radar_perception.dll` (`build_native.py`), verify `test_native_parity.py` (`>= 99.8%` veto/class agreement, latency delta `< +0.03 ms/frame`), and pass `./gradlew testDebugUnitTest`.

---

### Phase 5 — Automated Retraining & Cross-DSP Self-Adaptation Loop *(Est. 1 day)*
**Goal:** Make improving the classifier as easy as collecting a new drive — eliminating manual retuning whenever DSP firmware changes!

#### [NEW] `tools/radar_classifier/retrain_pipeline.py`
- Single CLI command that runs `dataset_builder` → `eda_feature_audit` → `train_classifier` → `replay_benchmark` regression check across all holdout sessions.
- Refuses to overwrite `app/src/main/assets/radar_track_classifier.json` unless the new model **beats or matches** the previous model on both **Dynamic FP rate** and **Vision Recall** + `11/11` scene scorecard!
- Optionally supports **relaxing Stage 2B's rigid `4-hit` gate** (`3-of-5` hits) now that Stage B's `P_real` gate handles ghost suppression — unlocking higher moving recall (even on sparser DSP builds like Dec 24!) *at the same time* as lower false positives!

---

## 6. Verification Plan

### Automated Tests
1. **Unit Tests (Python & C++17 Parity):**
   ```powershell
   & "C:\Users\rakadu1.AHEAD\.conda\envs\roadsense-mcap\python.exe" -m pytest tools/radar_perception_core/tests/
   & "C:\Users\rakadu1.AHEAD\.conda\envs\roadsense-mcap\python.exe" tools/radar_perception_core/verify_refactor_parity.py
   ```
2. **Scene Classifier Safety Regression (`11/11` PASS Mandatory):**
   ```powershell
   & "C:\Users\rakadu1.AHEAD\.conda\envs\roadsense-mcap\python.exe" tools/radar_perception_core/calibrate_scene_priors.py
   ```
3. **Multi-Drive Holdout Benchmarks (`20261209`, `20261218`, `20261224`):**
   ```powershell
   & "C:\Users\rakadu1.AHEAD\.conda\envs\roadsense-mcap\python.exe" -m tools.radar_perception_core.replay_benchmark --session D:\Work\Android_logs\DECEMBER\session_20261218_143022 --vision-json tools\vision\output\json\session_20261218_143022_vision_tracks.json --source-mcap D:\Work\Android_logs\DECEMBER\session_20261218_143022\session_20261218_143022.mcap --backend native
   ```
4. **Android JVM Unit Tests:**
   ```powershell
   $env:JAVA_HOME = "C:\Users\rakadu1.AHEAD\Android_Studio\android-studio-quail4-windows\android-studio\jbr"; ./gradlew testDebugUnitTest
   ```

### Manual Verification
1. **Phase 0 Label Audit:** Inspect 15–20 auto-labeled `HARD_NOISE_GHOST` and `CAR`/`PEDESTRIAN` timestamps in Foxglove Studio to verify Vision-to-Radar label purity (`>= 95%`).
2. **Phase 3 Shadow-Mode Foxglove Review:** Export a Shadow-Mode dual-tracker MCAP on `session_20261218_143022` showing `[R:xx%]` scores on every track — visually confirm that flagged low-`P_real` tracks are genuine ghosts and zero real in-path targets are misflagged before enabling `ACTIVE` veto.
3. **Phase 4 On-Device Check (User Build):** User builds & installs APK, verifies live `Src:Dual` OpenGL BEV labels, `procTimeUs` (`< 1 ms`), and zero UART drops.
