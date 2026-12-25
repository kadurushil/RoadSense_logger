# Walkthrough — Plan #138: Vision-Supervised Probabilistic Radar Track Classifier & Noise Rejection (Stage B)

> **Plan Document:** [138_plan_vision_supervised_radar_track_classifier_and_noise_rejection.md](138_plan_vision_supervised_radar_track_classifier_and_noise_rejection.md)  
> **Date:** 2026-12-25  
> **Status:** Complete & Verified (Phases 0–5)

---

## 1. What Was Built

We implemented **Stage B**, an offline-trained, zero-dependency runtime **Two-Head Probabilistic Radar Track Classifier** that operates strictly **after** Stage 2B tracking and Stage 5 DOGMa scene suppression:

1. **Head 1 (Primary Goal — Dynamic Ghost / Noise Veto):**
   - Outputs a temporally smoothed calibrated probability `P_real` ∈ [0, 1] (`p_real_pct` 0–100) for every Dynamic (`D*`) track using a 32-tree depth-4 GBDT compiled into flat arrays.
   - Leaves DOGMa's geometric `WALL` / `BUILDING` / `FOLIAGE_CURB` static veto **100% intact** (`dynamic_only_veto = true`).
   - Enforces **4 layered anti-false-negative safeguards**:
     1. Track-level only (never removes raw TLV 1 radar detections).
     2. Conservative default threshold `tau_real_veto = 0.15` (hard-capped at `<= 1.0%` real-target FN loss on `VAL`).
     3. Recursive Bayesian logit EMA (`alpha = 0.30`) with `min_veto_frames = 2` confirmed frames of hysteresis on top of Stage 2B confirmation.
     4. Hard physical **In-Path Shield** (`|x| <= 1.8 m` AND `excess_snr_max >= 4.0 dB` is immune to noise veto).
2. **Head 2 (Secondary Goal — 4-Class Dynamic Semantic Upgrade):**
   - Upgrades Dynamic tracks from coarse `VEHICLE` / `VRU` into 4 finer classes — **`CAR` (8)**, **`TRUCK_BUS` (9)**, **`TWO_WHEELER` (10)**, and **`PEDESTRIAN` (11)** — using 4 × 24 depth-4 trees with EMA logit smoothing (`min_confidence_pct = 55`).
   - Keeps all static semantic classes (`PARKED_VEHICLE`, `STATIC_HAZARD`, `POLE`, `WALL_BARRIER`) intact.
3. **Per-Session YOLO Self-Validation & 1-Command Retraining Pipeline:**
   - Added an automated scorecard grading Stage A vs. Stage B against YOLO26 Vision (overall recall, `IN_PATH` recall, Dynamic FP reduction, and 4-class confusion matrix) plus a 1-command retraining + holdout regression gate script.

---

## 2. File Inventory (Created & Modified)

### Phase 0–2 & 5: Offline Dataset, EDA, Training & Retraining (`tools/radar_classifier/`)
| File | Role |
|---|---|
| `tools/radar_classifier/feature_extractor.py` | Extracts 45 candidate features across Families A–G, including 200-frame rolling static background median (`snr_above_bg_margin_db`) and 12-frame per-`tid` ego-warped history buffer. |
| `tools/radar_classifier/dataset_builder.py` | 4-bucket occlusion-aware & interior-FOV YOLO26 auto-labeler (`REAL_DYNAMIC_CLASS`, `HARD_NOISE_GHOST`, `STATIC_STRUCTURE`, `IGNORE`). Generated `750,932` track-frames across 12 sessions (`reports/stage_b_dataset/track_features_v1.npz`). |
| `tools/radar_classifier/eda_feature_audit.py` | Single-feature ROC-AUC, 4-class Mutual Information, LightGBM gain, collinearity pruning (`|r| > 0.92`), and Cross-DSP KS drift audit. |
| `tools/radar_classifier/train_classifier.py` | Session-grouped training strictly on **pre-`DSP_Z_FIX` road logs**, 3-model benchmark (Naive Bayes vs. LogReg vs. Depth-4 GBDT), conservative `tau_real` selection, and flat-array JSON export with `0.00e+00` LightGBM parity assertion. |
| `tools/radar_classifier/export_cpp_header.py` | Compiles `radar_track_classifier.json` into zero-heap C++17 `constexpr` arrays (`%.17g` full double precision). |
| `tools/radar_classifier/yolo_self_validator.py` | Automated per-session Stage A vs. Stage B YOLO26 self-validation scorecard (recall, `IN_PATH` recall, Dynamic FP, 4-class confusion matrix). |
| `tools/radar_classifier/retrain_pipeline.py` | 1-command retrain (`dataset_builder` → `eda_feature_audit` → `train_classifier` → `export_cpp_header` → `build_native`) with automatic holdout regression gate. |

### Phase 3: Zero-Dependency Python Runtime & Foxglove MCAP Export
| File | Changes |
|---|---|
| `app/src/main/assets/radar_track_classifier.json` | Portable `119.5 KB` flat-array Stage B model (30 DSP-resilient Dynamic features, Head 1 = 32 trees, Head 2 = 4 × 24 trees). |
| `tools/radar_perception_core/scene/track_classifier.py` | Zero-ML-dependency `StageBTrackClassifier` supporting `OFF`, `SHADOW`, and `ACTIVE` modes with 200-frame rolling background median & 12-frame per-`tid` history ring buffer. |
| `tools/radar_perception_core/{data_models,tuning,profile,engine}.py` | Added `TrackOutput.p_real_pct`, `stage_b_mode` (`ACTIVE` default), and Stage B invocation immediately after `track_promoter.apply(...)`. |
| `tools/radar_perception_core/mcap_writers.py` | Color-coded `CAR`, `TRUCK_BUS`, `TWO_WHEELER`, and `PEDESTRIAN` in Foxglove `/radar/tracks` and appended semantic tag + `R:xx%` confidence to 3D labels. |

### Phase 4: Zero-Heap Shared C++17 Native Core & Android GL BEV
| File | Changes |
|---|---|
| `app/src/main/cpp/radar_perception_core/include/rpc_types.h` | Added `RPC_CLASS_CAR = 8`, `RPC_CLASS_TRUCK_BUS = 9`, `RPC_CLASS_TWO_WHEELER = 10`, `RPC_CLASS_PEDESTRIAN = 11`, `RPC_STAGE_B_OFF/SHADOW/ACTIVE`, `RpcProfile.stage_b_mode`, and `RpcTrackOutput.p_real_pct`. |
| `app/src/main/cpp/radar_perception_core/src/scene/track_classifier{,_weights}.{hpp,cpp}` | Fixed 128-slot ring buffers, 200-frame rolling background median, and flat-array tree inference with **zero per-frame heap allocation**. |
| `app/src/main/cpp/radar_perception_core/{src/engine.{hpp,cpp},src/profile/sensor_profile.cpp,CMakeLists.txt}` | Wired `stage_b_classifier_.apply(...)` into `RadarPerceptionEngine::step()`, defaulted `stage_b_mode = RPC_STAGE_B_ACTIVE`, and added source to CMake. |
| `tools/radar_perception_core/native_engine.py` | Synced ctypes ABI (`_CLASS_NAMES` 8–11, `_RpcProfileC.stage_b_mode`, `_RpcTrackOutputC.p_real_pct`). |
| `app/src/main/java/com/bajajauto/roadsense/ui/components/gl/BevGlVertexPacker.kt` | Added distinct 2D/3D colors, bounding-box heights, and tags (`CAR`, `TRK`, `2W`, `PED`) for the 4 dynamic semantic classes. |

---

## 3. Experimental Results & Verification

### 3.1 Strict Pre-`DSP_Z_FIX` Dataset Boundary
Model training and threshold calibration used **only pre-`DSP_Z_FIX` road-driving sessions**:
- **`TRAIN` (5 sessions):** `20261021_112414`, `20261120_112453`, `20261124_120846`, `20261209_172815`, `20261216_165154`
- **`VAL` (1 session):** `20261217_170854`
- **`HOLDOUT_1218` (Locked Unseen Pre-Z-FIX):** `20261218_143022` (`36,022` frames)
- **`HOLDOUT_1224` (Unseen New-DSP Stress Test):** `20261224_114349` (excluded from training/VAL; used only to test DSP generalization)
- **Excluded from Training & Validation:** All `20261224*` / `*DSP_Z_FIX*` sessions and the 3 `20261223*` handheld corner-reflector tests.

### 3.2 Phase 1 — Top Discriminative & DSP-Resilient Features
The Phase 1 audit (`reports/stage_b_eda/feature_ranking.md`) confirmed that Dynamic ghost vs. real separation is dominated by **point cardinality, cluster compactness, SNR dispersion, and ego-warped motion coherence** — all with low Cross-DSP KS drift (`< 0.16`):

| Feature | Dynamic `D*` Noise AUC | 4-Class MI | Cross-DSP KS Drift |
|---|---:|---:|---:|
| `num_points_max` | `0.889` | `0.199` | `0.157` |
| `num_points_range_norm` | `0.864` | `0.188` | `0.148` |
| `num_points_std` | `0.833` | `0.056` | `0.126` |
| `point_density` | `0.830` | `0.118` | `0.137` |
| `snr_spatial_std_db` | `0.784` | `0.048` | `0.138` |
| `excess_snr_max_db` | `0.780` | `0.119` | `0.081` |
| `world_displacement_m` | `0.772` | `0.121` | `0.052` |
| `hit_rate` | `0.757` | `0.106` | `0.044` |
| `area_m2` / `major_size_m` | `0.681` / `0.737` | `0.348` / `0.322` | `0.146` / `0.142` |

![Phase 1 Feature Discriminative Power vs Cross-DSP Drift](../../../reports/stage_b_eda/01_feature_auc_and_dsp_drift.png)

### 3.3 Phase 2 — Model Family Benchmark & Pareto Tradeoff
Benchmarking 3 model families (`reports/stage_b_model/training_report.json`) confirmed that **Shallow Depth-4 GBDT** outperformed both Gaussian Naive Bayes and L2 Logistic Regression across every unseen split, including the unseen new-DSP `20261224` log:

| Model Family | `VAL` Smoothed AUC (`1217`) | `HOLDOUT_1218` AUC (Pre-Z-FIX) | `HOLDOUT_1224` AUC (Unseen New DSP) | Ghost Rej @ `tau=0.15` (`1218`) | Real FN Loss @ `tau=0.15` (`1218`) |
|---|---:|---:|---:|---:|---:|
| Gaussian Naive Bayes | `0.8058` | `0.8222` | `0.7910` | `66.24%` | `16.08%` (unacceptable) |
| L2 Logistic Regression | `0.8428` | `0.8350` | `0.8339` | `17.85%` | `0.82%` |
| **Shallow Depth-4 GBDT (Selected)** | **`0.8457`** | **`0.8774`** | **`0.8466`** | **`26.16%`** | **`0.88%`** |

- **LightGBM ↔ Flat-Array JSON Parity:** `Head 1 max|err| = 0.00e+00`, `Head 2 max|err| = 0.00e+00`.

![Head 1 Real-Target Recall vs Ghost Rejection Pareto Curve](../../../reports/stage_b_model/01_head1_pareto_curve.png)

### 3.4 Phase 3 — End-to-End YOLO26 Self-Validation (`session_20261218_143022`, 36,022 Frames)

| Metric | Stage A (Baseline) | Stage B (`tau=0.15`, Default) | Stage B (`tau=0.25`, Balanced) |
|---|---:|---:|---:|
| Overall Vision Recall | `55.52%` | `55.22%` (`-0.30 pts`) | `54.86%` (`-0.66 pts`) |
| **`IN_PATH (<= 1.8 m)` Vision Recall** | `55.23%` | **`55.16%` (`-0.07 pts`)** | `54.97%` (`-0.26 pts`) |
| In-Path Hard-Guard Saves | — | `36` | `128` |
| Dynamic Ghosts Vetoed (Track-Frames) | `0` | **`2,715`** | **`6,394`** |
| In-FOV Dynamic Unmatched (FP) Rate | `65.87%` | `64.87%` (`-1.00 pt`) | **`63.12%` (`-2.75 pts`)** |
| **4-Class `VEH` vs. `VRU` Accuracy** | — | **`89.12%`** | **`89.30%`** |
| **4-Class Exact Accuracy** (`8,971` obs) | — | **`72.11%`** | `72.05%` |

**Per-Class Radar-Only Semantic Scorecard (Unseen `20261218`, `tau = 0.15`):**

| Radar Class | Vision Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `PEDESTRIAN` | `4,845` | **`89.7%`** | **`87.5%`** | **`88.6%`** |
| `TWO_WHEELER` | `283` | `33.6%` | **`84.8%`** | `48.1%` |
| `CAR` | `1,711` | `55.5%` | `57.9%` | `56.7%` |
| `TRUCK_BUS` | `2,132` | `57.1%` | `46.8%` | `51.5%` |

### 3.5 Phase 4 — C++17 Native Parity, Latency & Automated Test Suite
| Verification Check | Command / Scope | Result |
|---|---|---|
| **C++17 Shared Library Build** | `python tools/radar_perception_core/build_native.py` (`-O3 -Wall -Wextra -fno-fast-math`) | **PASS** — `0` warnings, `radar_perception.dll` (`542,469` bytes) |
| **Python ↔ C++17 Parity (2,000 Real Frames)** | `session_20261218_143022`, Stage B `ACTIVE` | **PASS** — Surviving TID set **`2,000 / 2,000 (100.00%)`**, semantic class **`3,913 / 3,913 (100.00%)`**, `p_real_pct` within `<= 1%` on **`99.11%`** |
| **C++17 Runtime Latency** | 2,000 frames on PC x86-64 | **`353.9 µs` mean (`374.0 µs` P50)** with Stage B `ACTIVE` (`< 15 µs/frame` overhead) |
| **Python Unit Tests** | `python -m unittest discover -s tools/radar_perception_core/tests -v` | **PASS** — `36` tests OK (`1` skipped: archived `1209` log) |
| **Android Gradle JVM Tests** | `./gradlew testDebugUnitTest` (JBR `JAVA_HOME`) | **PASS** — `BUILD SUCCESSFUL in 24s` |

---

## 4. Operational Usage & Tuning Guide

### Switching Threshold (`0.15` Ultra-Safe Default vs. `0.25` Balanced)
- Run YOLO self-validation at any threshold on any Vision-annotated session:
  ```powershell
  C:\Users\rakadu1.AHEAD\.conda\envs\roadsense-mcap\python.exe -m tools.radar_classifier.yolo_self_validator `
    --session-dir "D:\Work\Android_logs\DECEMBER\session_20261218_143022" `
    --tau-real 0.25
  ```
- To run Stage B in diagnostic shadow mode (scores `p_real_pct` and upgrades 4-class labels without vetoing any tracks), set `stage_b_mode = "SHADOW"` (Python) or `RPC_STAGE_B_SHADOW` (C++17).

### 1-Command Retraining on Future Road Logs
```powershell
C:\Users\rakadu1.AHEAD\.conda\envs\roadsense-mcap\python.exe -m tools.radar_classifier.retrain_pipeline
```
