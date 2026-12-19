# Custom Radar Perception & DOGMa Tracker — Master Mind Map

> **Purpose:** Single entry-point knowledge graph & index tracking every architectural pillar, git milestone (`Plan #130` → `Plan #136`), empirical dataset, bug fix, and deep-dive document for RoadSense's Dual-Path Radar Perception Engine.  
> **Intended Audience:** Engineers preparing leadership/team presentations, new team members, and autonomous AI coding agents.  
> **Rule:** Keep this file lean and structural—detailed equations, tables, and post-mortems live in the linked deep-dive documents below.  
> **Last Updated:** 2026-12-19 *(through commit `770bcb7` on `Vision`)*  

---

## 1. Visual Mind Map (6 Core Pillars)

```mermaid
flowchart TD
    HUB["CUSTOM RADAR PERCEPTION\n(Dual-Path GTRACK + DOGMa + Stage 2D)\n9941954 .. 770bcb7"]

    HUB --> P1["1. ROADMAP & PLANS\n#130..#136 Milestones\n07_PERCEPTION_AND_VALIDATION/"]
    HUB --> P2["2. RADAR PHYSICS\n34 Sessions / 501k Frames\n02_Radar_Sensor_Characterization..."]
    HUB --> P3["3. SCENE CLASSIFIER\nDOGMa Weak Supervision (11/11)\n01_ & 03_Scene_Analyzer..."]
    HUB --> P4["4. RUNTIME TRACKER\nStages 0 -> 1 -> 2A..2D\nDual_Path_DOGMa_Tracker..."]
    HUB --> P5["5. BUG POST-MORTEMS\nTrackBugs #1-#10 + Audits\nTracker_changelog.md"]
    HUB --> P6["6. C++17, ANDROID & TOOLS\n0.245ms C++, Live GL BEV,\nMCAP & Web Dashboard"]

    P1 --> P1_A["130: Master Roadmap"]
    P1 --> P1_B["131-132C: Dual-Path + Scene"]
    P1 --> P1_C["133-135: C++17 + Sidecar + Web"]
    P1 --> P1_D["136: Stage 2D ADAS Contract"]

    P2 --> P2_A["Polar Noise & Z-Sign (-1)"]
    P2 --> P2_B["25-pt Azimuth LUT & CFAR"]
    P2 --> P2_C["Vision Class x Range Priors"]
    P2 --> P2_D["Test Protocol (W1-W11)"]

    P3 --> P3_A["6 Structural Classes\n(BLDG/WALL/FOLIAGE/POLE/GUARD/OBJ)"]
    P3 --> P3_B["Asymmetric Foliage Safety"]
    P3 --> P3_C["11/11 Scenario Scorecard"]
    P3 --> P3_D["Team Pitch & Q&A Guide"]

    P4 --> P4_A["4-Tier Ego Motion + ZUPT"]
    P4 --> P4_B["DOGMa 120x160 Grid & Ray Carve"]
    P4 --> P4_C["6D IMM-EKF + Displacement Guard"]
    P4 --> P4_D["Stage 2D Promotion (7 ADAS Classes)"]

    P6 --> P6_A["libradar_perception.so / .dll"]
    P6 --> P6_B["Android Onb/Custom/Dual BEV"]
    P6 --> P6_C["Foxglove MCAP + Pull Selected"]
```

---

## 2. Document Navigation Index (Start Here → Deep Dives)

### A. Core Study & Presentation Guides *(Recommended Study Sequence)*
1. **[Dual_Path_DOGMa_Tracker_Architecture_Deep_Dive.md](Dual_Path_DOGMa_Tracker_Architecture_Deep_Dive.md)** — *End-to-end runtime pipeline overview (Stages 0 → 2D, coordinate frames, Z-sign fix, Foxglove FLU).*
2. **[07_GTRACK_IMM_EKF_Polar_DBSCAN_and_Arbitration_Deep_Dive.md](07_GTRACK_IMM_EKF_Polar_DBSCAN_and_Arbitration_Deep_Dive.md)** — *Exact math for the 6D world-velocity `CV/CA` IMM-EKF, Polar 2D DBSCAN, displacement guards, Stage `6B`, and `Part A` arbitration.*
3. **[04_DOGMa_Occupancy_Grid_Mathematics_and_Road_Corridor.md](04_DOGMa_Occupancy_Grid_Mathematics_and_Road_Corridor.md)** — *Bayesian log-odds grid ($120 \times 160$), free-space ray carving, bilinear ego-warp & low-speed diffusion mechanics, curved $x_c(y)$, and `ZONE_BEYOND_STRUCTURE`.*
4. **[02_Radar_Sensor_Characterization_and_Classifier_Training_Deep_Dive.md](02_Radar_Sensor_Characterization_and_Classifier_Training_Deep_Dive.md)** — *How `radar_sensor_profile.json` was learned from **34 sessions / 501,583 frames / 9 Vision MCAPs** (polar jitter, 25-point azimuth LUT, Z-trust, YOLO26 Class × Range priors).*
5. **[03_Scene_Analyzer_Classifier_Training_and_Presentation_Guide.md](03_Scene_Analyzer_Classifier_Training_and_Presentation_Guide.md)** — *How `SceneStructureAnalyzer` was calibrated via weak supervision (`scene_structure_profile.json`, `11/11` scorecard) & team Q&A.*
6. **[05_Legacy_Onboard_vs_Custom_Tracker_Evidence_and_Pitch_Playbook.md](05_Legacy_Onboard_vs_Custom_Tracker_Evidence_and_Pitch_Playbook.md)** — *Hard Vision-grounded benchmark metrics (`+15.79 pts` 40–70m recall, `−97.7%` false `D*`, `99.8%` `PARKED_VEHICLE` purity) + **10-Slide Presentation Blueprint**.*
7. **[08_CPP17_Core_Android_NDK_Live_BEV_and_MCAP_Pipeline.md](08_CPP17_Core_Android_NDK_Live_BEV_and_MCAP_Pipeline.md)** — *Zero-heap C++17 (`0.245 ms/frame`), Android NDK JNI isolation (`Bug #29`), live GL BEV (`Struct ON`), `custom_perception_live.bin` sidecar & MCAP tooling.*
8. **[01_DOGMa_Scene_Classifier_Training_and_Calibration_Guide.md](01_DOGMa_Scene_Classifier_Training_and_Calibration_Guide.md)** & **[RADAR_CHARACTERIZATION_TEST_PROTOCOL.md](RADAR_CHARACTERIZATION_TEST_PROTOCOL.md)** — *Field bookmark evidence log (W1–W11) & driving protocol.*

### B. Engineering Evolution: Plans, Walkthroughs & Git History (`9941954` → `770bcb7`)

| Milestone | Key Commits | What Was Achieved | Spec & Walkthrough Docs |
| :--- | :--- | :--- | :--- |
| **Plan #130** | `9941954` | Master roadmap for DSP characterization & standalone tracker replacement | [`130_plan_...`](../Implementations/07_PERCEPTION_AND_VALIDATION/130_plan_radar_characterization_and_custom_perception_tracker.md) |
| **Plan #131** | `101bc88`, `ca1db9a` | Vision-guided DSP characterization suite across 34 drives (`radar_sensor_profile.json`) | [`131_plan_...`](../Implementations/07_PERCEPTION_AND_VALIDATION/131_plan_phase1_vision_guided_dsp_characterization.md) · [`131_walkthrough`](../Implementations/07_PERCEPTION_AND_VALIDATION/131_walkthrough_dsp_characterization_baseline.md) |
| **Plan #132** | `177224d`, `b48b848` | Standalone Dual-Path core (`EgoMotion` + `Preprocessor` + `DOGMa` + `IMM-EKF`) + MCAP exporter | [`132_plan_...`](../Implementations/07_PERCEPTION_AND_VALIDATION/132_plan_phase2_custom_dual_path_radar_tracker.md) · [`132_walkthrough`](../Implementations/07_PERCEPTION_AND_VALIDATION/132_walkthrough_dual_path_radar_tracker.md) |
| **Plan #132B** | `7c88184`, `dbb2bc6`, `1187b70` | `SceneStructureAnalyzer` + smooth curved `/radar/road_corridor` + `/radar/sceneanalyzer` + Hard Inner Gate (`±2.2 m`) | [`132b_plan_...`](../Implementations/07_PERCEPTION_AND_VALIDATION/132b_plan_occupancy_grid_road_corridor_and_structural_priors.md) · [`132b_walkthrough`](../Implementations/07_PERCEPTION_AND_VALIDATION/132b_walkthrough_road_corridor_and_structural_priors.md) |
| **Plan #132C** | `ca11014`, `70d3279`, `76de166`, `0fc08a3` | Range-adaptive `POLE_EXEMPT` rescue, `FOLIAGE_CURB` un-blindfolding, corner absorption, Part A zero-overlap arbitration (`11/11` PASS) | [`132c_plan_...`](../Implementations/07_PERCEPTION_AND_VALIDATION/132c_plan_scene_classifier_pole_refinement_and_structural_fingerprints.md) · [`132c_walkthrough`](../Implementations/07_PERCEPTION_AND_VALIDATION/132c_walkthrough_pole_exempt_refinement.md) |
| **Plan #133** | `6f14d96`, `356d776` | Inverted DSP `z_sign = -1.0` fix, `overhead_z_min = 3.85 m`, zero-copy MCAP passthrough (5× speedup) | [`133_plan_...`](../Implementations/07_PERCEPTION_AND_VALIDATION/133_plan_z_sign_fix_and_mcap_optimization.md) · [`133_walkthrough`](../Implementations/07_PERCEPTION_AND_VALIDATION/133_walkthrough_z_sign_fix_and_fast_mcap.md) |
| **Plan #134** | `132d146`, `ea0eaaa`, `229da8b`, `f70f254`, `ba7f36d` | Modular C++17 perception core (`0.245 ms/frame`), Python `ctypes` parity tests, Android NDK JNI + live OpenGL ES 3.0 `ONBOARD / CUSTOM / DUAL` + `DOGMa` | [`134_plan_...`](../Implementations/07_PERCEPTION_AND_VALIDATION/134_plan_shared_cpp17_perception_core_android_ndk_and_python.md) · [`134_walkthrough`](../Implementations/07_PERCEPTION_AND_VALIDATION/134_walkthrough_shared_cpp17_perception_core_android_ndk_and_python.md) |
| **Plan #135** | `64d3599`, `8604d1d`, `e85b9b8`, `1cc80d7`, `be9d44f` | Live Android `custom_perception_live.bin` sidecar + 3-way MCAP compare + Web Dashboard single-pass + **`Struct ON`** outline + **`Pull Selected`** | [`135_plan_...`](../Implementations/07_PERCEPTION_AND_VALIDATION/135_plan_web_dashboard_and_live_custom_tracker_mcap_pipeline.md) · [`135_walkthrough`](../Implementations/07_PERCEPTION_AND_VALIDATION/135_walkthrough_web_dashboard_and_live_custom_tracker_mcap_pipeline.md) |
| **Plan #136** | `d908b16`, `5c80009`, `fc33ca9`, `770bcb7` | Stage 2D `TrackPromotionGate` (7 ADAS classes, 1:1 consolidation, wall veto, `POLE <= 3.5 m`, `WALL_BARRIER <= 2.2 m`, boundary & standstill guards) in Python, C++17 & Android | [`136_plan_...`](../Implementations/07_PERCEPTION_AND_VALIDATION/136_plan_perception_sensor_object_promotion_and_adas_contract.md) |

### C. Bug Knowledge Base & Hardware Context
- **[Tracker_changelog.md](../RADAR_PROCESSING/Tracker_changelog.md):** Root-cause post-mortems for **`TrackBug #1` through `TrackBug #10`** (BPM `±15.18 m/s` V-lines, stuck CAN IMU & CW+ phone gyro, `200 ms` CAN IIR lag -> direct `VCU_Vehicle_Info3` wheel speed, unwindowed azimuth FFT `±36°` sidelobes, phantom lateral spikes, light pole `ID 7082` rescue, inverted DSP Z).
- **Hardware/UART Baseline Context:** [`02_RADAR_AND_HIGH_SPEED_SERIAL.md`](../../context/02_RADAR_AND_HIGH_SPEED_SERIAL.md) (3.125 Mbps UART & 64KB ring buffer), [`09_HANDOVER_RADAR_SCHEDULER_STARVATION_BUG29.md`](../../context/09_HANDOVER_RADAR_SCHEDULER_STARVATION_BUG29.md), [`Future_stuff.md`](../../Future_stuff.md) (incl. `9.4.7` Semantic Segmentation DOGMa Auto-Labeler).

---

## 3. Foundational Shifts Over the Legacy Onboard Tracker

1. **Empirical Physics Calibration vs. Arbitrary Tuning:** Every gate (`0.65 m/s` static floor, `0.466°` boresight sigma, 25-pt gain LUT, `z_sign = -1.0`) was measured from **501,583 real radar frames** (`radar_sensor_profile.json`), not guessed.
2. **Direct VCU Wheel Speed + 4-Tier Fallback:** Eliminated the `>=200 ms` IIR lag & freezing of the radar board's TLV 5 CAN speed (`VCU_Vehicle_Info3` + RANSAC reverse sign + Phone IMU + ZUPT lock).
3. **World-Velocity Dual-Path Splitting:** Dynamic 6D IMM-EKF (`CV + CA`) handles *moving* targets (`D1..9999`), while a $120 \times 160$ ego-warped DOGMa grid handles *stationary* environment accumulation (`S10001+`) + `SceneStructureAnalyzer`—eliminating wall drift and double ego subtraction.
4. **DOGMa Static-Dominance & Cross-Path Arbitration:** Zero dynamic/static overlap (`Part A` OBB exclusion + `Stage 6B` pruner reduced false dynamic static-clutter frames by **−97.7%**).
5. **Curved Free-Space & Asymmetric Road Corridor:** Independent left/right corridor widths (`[2.2, 10.0 m]`) + `ZONE_BEYOND_STRUCTURE` ray shadowing + `20 Hz` `drivable_length_m` horizon.
6. **Perception Sensor Contract (`Stage 2D`):** `TrackPromotionGate` turns noisy detections into **7 clean, confirmed-only ADAS classes** (`VEHICLE`, `VRU`, `PARKED_VEHICLE`, `STATIC_HAZARD`, `POLE`, `WALL_BARRIER`) with `adas_zone` tags and **0% foliage leakage**.
7. **Single-Source C++17 Across PC & Phone:** Runs at **`0.245 ms/frame`** on PC (`radar_perception.dll`) and live on Android NDK (`libradar_perception.so`) with bit-for-bit parity (`35/35` tests) without ever altering raw `radar_frames.bin`.

---

## 4. Codebase Quick-Locator Map

| Subsystem / Concept | Python Reference (`tools/`) | C++17 Core (`app/src/main/cpp/radar_perception_core/`) | Android Kotlin (`app/src/main/java/.../roadsense/`) |
| :--- | :--- | :--- | :--- |
| **Calibration & Training** | `radar_characterization/*.py`, `radar_perception_core/calibrate_scene_priors.py` | Loads profile via `RpcProfile` / `assets/radar_sensor_profile.json` | Bundled `app/src/main/assets/radar_sensor_profile.json` |
| **Stage 0: Ego Motion** | `radar_perception_core/ego_motion.py` | `src/ego/ego_motion.cpp`, `doppler_ransac.cpp` | `RadarViewModel.kt` (feeds VCU CAN + Phone 200Hz IMU + GNSS) |
| **Stage 1: Physics & Multipath** | `radar_perception_core/physics_preprocessor.py` | `src/physics/physics_preprocessor.cpp`, `multipath_tagger.cpp` | — |
| **Stage 2A: DOGMa Grid** | `radar_perception_core/occupancy_grid.py` | `src/grid/occupancy_grid.cpp` | `BevGlVertexPacker.kt` (`packCustomDogma2D/3D`) |
| **Stage 2A-2/2C: Scene & Corridor** | `radar_perception_core/road_corridor.py` | `src/scene/structure_classifier.cpp`, `road_corridor.cpp` | `BevGlVertexPacker.kt` (`packCustomStructures` / `Struct ON`) |
| **Stage 2B: Dynamic IMM-EKF** | `radar_perception_core/gtrack_dynamic_tracker.py` | `src/tracking/gtrack_manager.cpp`, `imm_ekf.cpp`, `polar_dbscan.cpp` | — |
| **Stage 2D: Track Promotion** | `radar_perception_core/track_promoter.py` | `src/scene/track_promoter.cpp` | `CustomPerceptionSnapshot.kt`, `RadarPerceptionNative.kt` |
| **PC MCAP & Dashboard** | `replay_benchmark.py`, `mcap_writers.py`, `convert_session_to_mcap.py`, `web_dashboard/index.html` | `native_engine.py` (ctypes ABI) | `CustomPerceptionSessionRecorder.kt` (`custom_perception_live.bin`) |
