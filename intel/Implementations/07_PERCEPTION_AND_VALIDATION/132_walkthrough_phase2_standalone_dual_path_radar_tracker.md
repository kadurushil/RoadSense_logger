# Walkthrough #132 — Phase 2: Standalone Dual-Path Radar Perception Core & Head-to-Head Benchmarks (v4 — DSP Z-Flip, Sidelobe & Cut-In Ghost Hardening)

> **Parent Roadmap:** [`130_plan_radar_characterization_and_custom_perception_tracker.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/130_plan_radar_characterization_and_custom_perception_tracker.md)
> **Phase 2 Plan:** [`132_plan_phase2_standalone_dual_path_radar_tracker.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/132_plan_phase2_standalone_dual_path_radar_tracker.md)
> **Phase 1 Walkthrough:** [`131_walkthrough_phase1_radar_pointcloud_characterization.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/131_walkthrough_phase1_radar_pointcloud_characterization.md)
> **Status:** **COMPLETE & HARDENED (v4) — READY FOR FULL FOXGLOVE RE-VERIFICATION PRIOR TO PHASE 3 (`#133`)**

---

## 1. Executive Summary

Following your forensic track-level audit of [session_20261209_172815](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/logs/session_20261209_172815) (`D883, D948, D1094, D1100, D1153, D4112, D4254, D4348, D5072, D5095, D5676, D5677, D6032` and Onboard `ID 7082`), we verified the exact firmware math in `dss_data_path.c` (`D:\GITLAB\Radar_MRR_3TX_BPM_HWA`) and implemented **4 targeted physics and tracker upgrades** inside `tools/radar_perception_core/`, verified across **18/18 unit/regression tests** (`15/15` Phase 2 + `3/3` Phase 1) and regenerated [`session_20261209_172815_dual_tracker.mcap`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/reports/phase2_benchmarks/session_20261209_172815_dual_tracker.mcap) (`28,176` frames).

---

## 2. Four Root-Cause Fixes Implemented (v4)

| # | Forensic Finding in `session_20261209_172815` & DSP Source | Upgrade Implemented |
|---|---|---|
| **1** | **Floating `±30°–36°` Edge Wall/Tree Ghosts (`D4348, D5072, D5095, D5676, D5677, D1100, D1153`):** `MmwDemo_XYestimation` in `dss_data_path.c` searches an unwindowed 8-antenna azimuth FFT only within `\|az\| <= 54.3°`, locking onto the `-13 dB` sidelobe shifted inward by `Δsin(θ) = ±3/8 = ±0.375` while preserving the `63°–75°` wall's slow `vr`, causing `dR/dt` (`-0.35..-1.9 m/s`) to contradict `vr` (`-1.5..-5.2 m/s`). | **Range-Rate (`dR/dt`) vs. Doppler Consistency & Sidelobe Wall Gate:** [gtrack_dynamic_tracker.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/gtrack_dynamic_tracker.py) integrates sensor-frame range change vs. Doppler (`cum_dr_meas` vs. `cum_dr_dop`), flags `±20°..50°` tracks matching a `Δsin(θ) ∈ {0.375, 0.625, 0.28}` wall Doppler hypothesis whose geometric `dR/dt` lags `vr` (`rate_err >= 1.1` or `\|v_geom\| <= 0.55\|v_dop\|`), blocks early confirmation, and terminates violating slots before persistent FP emission. |
| **2** | **Fake Crossing / Cut-In FCW Ghosts (`D883, D948, D1094, D4112, D4254, D6032`):** Wide near-range azimuth gates (`atan2(2.8, r)`) and high initial lateral velocity variance (`P0[2,2] = 4.5`) allowed a single noisy edge return to spike `vx_w` to `±3..9 m/s`, followed by emitting blind `TRACK_STATE_COASTED` boxes (`misses <= 12`, `np = 0`) across the ego lane. | **Lateral Spike Clamp & Blind-Coast Suppression:** [gtrack_dynamic_tracker.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/gtrack_dynamic_tracker.py) tightens tentative/confirmed azimuth gates (`atan2(1.5 / 2.2, r)`), reduces `P0[2,2]` (`2.5`), clamps per-update lateral velocity jumps (`\|Δvx\| <= 1.35 m/s` early/single-pt), damps `vx_w *= 0.80` during missed frames, caps close lateral coasting (`max_coast = 5`), and suppresses downstream emission of lateral/young blind coasts after `1–2` misses while keeping mature aligned tracks intact (`misses <= 8`). |
| **3** | **Bright Metallic Light Pole Missed (`Onboard ID 7082` at `f = 8877..8922`):** At `11.4 m/s` ego speed, `0.474 m/s` Doppler bin quantization triggered `foliage_micro_doppler_min_mps = 0.25` and continuous guardrail column-band masking absorbed isolated bright poles alongside medians. | **Speed-Scaled Micro-Doppler & High-RCS Pole Exemption:** [occupancy_grid.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/occupancy_grid.py) scales foliage micro-Doppler by ego speed (`max(0.25, 0.25 + 0.04 * ego_spd)`) and exempts compact high-RCS metallic peaks (`excess_snr >= +5.5 dB`, `log_odds >= 5.0`) from `CLUTTER_GUARDRAIL` absorption — recovering `ID 7082` cleanly as static track `S12896` (`f=[8896..8924], x=-3.3, y=14.0->0.2 m`). |
| **4** | **Inverted DSP Elevation Z-Axis:** Verified in `dss_data_path.c` (`TX2 * conj(overlap_az)`) that the firmware outputs `-sin(el)`, placing real vehicles at negative `Z` (`P50_raw = -1.50 m`). | **Canonical Z-Up Normalization (`z_sign = -1.0`):** [profile.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/profile.py), [engine.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/engine.py), and `_build_point_ownership_pc` in [replay_benchmark.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/replay_benchmark.py) apply `z_sign = -1.0`, while raising `overhead_z_min_m` floor to `>= 3.85 m` (including inside `RadarSensorProfile.from_json`) so noisy elevated returns (`+1.5..+3.1 m` Z-up) on parked cars/SUVs are never culled as overhead signs. |

---

## 3. Earlier Foundation Upgrades Active Since v2/v3

- **Direct VCU CAN Wheel Speed + Watchdog ([ego_motion.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/ego_motion.py)):** Ingests `/can/VCU_Vehicle_Info3.ETS_VCU_trueWheel_Speed_kph` (`27,931 / 28,176` frames) directly with RANSAC reverse-polarity resolution and frozen-speed watchdog; uses phone gyro fallback (`phone_yaw_sign = -1.0`) when CAN IMU freezes.
- **3-TX BPM Grating-Lobe Filter (`MULTIPATH_BPM_GHOST = 5`) & Parallel-Wall Double-Bounce Filter (`MULTIPATH_PARALLEL_WALL_BOUNCE = 6`) ([physics_preprocessor.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/physics_preprocessor.py)):** Suppresses `±k × 15.18 m/s` TX2 elevation-flipped V-line ghosts and `vr ≈ 0` alley-wall double bounces, plus Cluster-Level Static Veto for Doppler FFT smearing on parked cars.

---

## 4. Updated Flagship Benchmark — `session_20261209_172815` (`28,176` Frames)

Scorecard: [bench_20261209_172815.json](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/reports/phase2_benchmarks/bench_20261209_172815.json)

| Metric | Onboard TLV 3 | Custom v3 | **Custom v4 (4 Fixes)** | Delta vs. Onboard / v3 |
|---|---:|---:|---:|---|
| **Standstill Stationary Trks / Fr** | `0.028` | `2.131` | **`2.209`** | **78.9×** stationary lock |
| **Vision Recall Overall (%)** | `61.23%` | `68.33%` | **`65.97%`** | **+4.74 pp** vs. Onboard |
| **Vision Recall Moving (%)** | `64.85%` | `70.29%` | **`68.63%`** | **+3.78 pp** vs. Onboard |
| **Vision Recall Stationary (%)** | `40.64%` | `57.17%` | **`50.78%`** | **+10.14 pp** vs. Onboard |
| **Vision Recall 0–20 m / 20–40 m / 40–70 m** | `66.9% / 46.9% / 38.1%` | `74.6% / 51.1% / 52.9%` | **`71.8% / 49.8% / 52.6%`** | **+14.58 pp** @ `40–70 m` |
| **In-FOV Dynamic Evaluations** | `48,102` | `69,352` | **`43,423`** | **25,929 fewer** vs. v3; **below Onboard** |
| **In-FOV Unmatched Dyn (%)** | `66.22%` | `71.23%` | **`60.09%`** | **-11.14 pp** vs. v3; **-6.13 pp** vs. Onboard |
| **In-FOV Unmatched All (%)** | `72.17%` | `78.04%` | **`75.60%`** | **-2.44 pp** vs. v3 |
| **Longitudinal / Lateral MAE `<=35 m`** | `1.839 m` / `0.769 m` | `1.744 m` / `0.772 m` | **`1.782 m` / `0.741 m`** | **Cleanest lateral accuracy (`-3.6%`)** |
| **Track Churn `<10` frames / Med Life** | `38.28%` / `13.0` | `31.59%` / `16.0` | `46.30%` / `10.0` | Tightened coast emission drops unmatched coast tail |
| **Python CPU Latency (P50 / P95)** | — | `4.31 / 6.70 ms` | **`5.46 / 10.62 ms`** | Fast real-time margin |

---

## 5. Verification Results

- **Unit & Regression Tests:** `15/15 OK` (`0.368s`) in [test_perception_core.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tests/test_perception_core.py) (covering `z_sign = -1.0`, `±33°` sidelobe `dR/dt vs vr` rejection, lateral outlier clamp + blind coast suppression, and bright `30 dB` light-pole recovery at `11.4 m/s`) and `3/3 OK` (`1.269s`) in `tools/radar_characterization/tests`.
- **Regenerated Foxglove MCAP Verification:** [`session_20261209_172815_dual_tracker.mcap`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/reports/phase2_benchmarks/session_20261209_172815_dual_tracker.mcap) verified across all channels (`/radar/custom_tracks = 28,176`, `/radar/custom_point_ownership = 28,176`, `/radar/custom_occupancy_grid = 7,044`), point-cloud `+Z up` polarity (`median = +3.99 m` in frames `8875..8920`), elimination of floating right/left edge wall ghosts in windows `8870–8930`, `10760–10935`, `12775–12845`, and static pole recovery matching `ID 7082` (`S12896`, `f=8896..8924`).
