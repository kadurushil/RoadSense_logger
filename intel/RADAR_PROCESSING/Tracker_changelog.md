# RoadSense Custom Radar Tracker — Bug Fix Changelog & Troubleshooting Knowledge Base

> **Purpose:** Concise registry and root-cause post-mortem knowledge base of all bugs, DSP quirks, physics failure modes, and performance bottlenecks discovered and resolved in RoadSense's standalone dual-path radar perception tracker (`tools/radar_perception_core/` and upcoming Phase 3 Kotlin port).
> **Location:** `intel/RADAR_PROCESSING/Tracker_changelog.md`
> **Style Reference:** Modeled on [`intel/debugging_and_troubleshooting_knowledge_base.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/debugging_and_troubleshooting_knowledge_base.md)
> **Maintenance Rule:** Every bug fix or physics upgrade to the custom tracker MUST add one row to the Quick-Reference Summary Matrix and one numbered `TrackBug #N` post-mortem subsection below.

---

## Quick-Reference Bug Fix Summary Matrix

| ID | Version / Commit | Concise Symptom | Root Cause | Affected Module(s) | Verified Impact |
|---|---|---|---|---|---|
| **TrackBug #1** | v2 (`177224d`) | Blue dynamic tracks form V-shaped streams from FOV edges marching toward `(0, 0)`. | (a) Double ego-velocity subtraction in EKF state; (b) TI 3-TX BPM `±15.18 m/s` disambiguation wrap flips TX2 elevation by `180°` (`\|elev\| = 25°–45°`). | `gtrack_dynamic_tracker.py`, `physics_preprocessor.py` | V-line ghosts eliminated (`MULTIPATH_BPM_GHOST = 5`); world-velocity IMM-EKF locked. |
| **TrackBug #2** | v2 (`177224d`) | Tracks smear sideways during turns; stationary cars drift laterally when ego turns. | Radar TLV 5 CAN IMU silently freezes at `0.0 rad/s` (`can_imu_stuck=False`); phone gyro is `CW+` (inverted vs. `CCW+` ISO) with `18 ms` windshield jitter. | `ego_motion.py`, `profile.py` | Stuck-CAN-yaw watchdog + `phone_yaw_sign = -1.0` + 0.35 EMA LPF verified on 74 real turn frames. |
| **TrackBug #3** | v2 (`177224d`) | Persistent phantom track at `0.60 m` ahead; roadside concrete walls fragment into dozens of small amber static boxes. | Bumper/radome self-reflection at `r < 1.35 m`; `1.5–3 m` specular spacing along walls defeated 8-connected CCL. | `physics_preprocessor.py`, `occupancy_grid.py` | Bumper mask `r < 1.35 m` + continuous longitudinal column-band `CLUTTER_GUARDRAIL` detector. |
| **TrackBug #4** | v2 (`b48b848`) | Foxglove `/radar/custom_point_ownership` lost `motion_class`, `clutter_hint`, `multipath_flag` inspector properties. | Temporary schema regression omitted packed custom fields in `PointCloud` serialization. | `replay_benchmark.py` | Restored full 28-byte stride (`x, y, z, world_vr, excess_snr, track_id, clutter_hint, motion_class, multipath_flag`). |
| **TrackBug #5** | v3 (`177224d`, `b48b848`) | Narrow-alley parked cars (`video_frame_index 3141–3840`) misclassified Dynamic; alley walls generate pacing ghosts. | (a) Radar TLV 5 CAN speed lags `≥200 ms` / freezes; (b) bright parked-car Doppler FFT leakage tails (`-1.0..-1.8 m/s`) sit alongside static core; (c) parallel wall `↔` ego double-bounce stays at `vr ≈ 0`. | `replay_benchmark.py`, `ego_motion.py`, `physics_preprocessor.py`, `occupancy_grid.py` | Direct `VCU_Vehicle_Info3` wheel speed (`27,931/28,176` fr) + Cluster Static Veto + `MULTIPATH_PARALLEL_WALL_BOUNCE = 6` (`-14,453` dyn FP evals). |
| **TrackBug #6** | v4 (`177224d`) | Floating edge tracks (`D1100, D1153, D4348, D5072, D5095, D5676, D5677`) hover stuck at `±30°–36°` edge of camera overlay while moving forward. | `MmwDemo_XYestimation` (`dss_data_path.c`) searches unwindowed 8-ant azimuth FFT only inside `\|az\| <= 54.3°`, locking onto `-13 dB` sidelobes shifted by `Δsin(θ) = ±3/8` while inheriting the `63°–75°` wall's slow `vr`. | `gtrack_dynamic_tracker.py` | Sensor `dR/dt` vs. Doppler consistency + `Δsin(θ)` sidelobe wall gate cleared all reported edge wall ghosts; Dyn Unmatched FP `71.23% → 60.09%`. |
| **TrackBug #7** | v4 (`177224d`) | Stray phantom tracks (`D883, D948, D1094, D4112, D4254, D6032`) cut across the ego lane with no physical object (FCW hazard). | Wide near-range azimuth gate (`atan2(2.8, r)`) + high `P0[2,2]=4.5` let 1 noisy hit spike `vx_w` to `±3..9 m/s`, then emitted `TRACK_STATE_COASTED` blindly for `12` frames (`0.60 s`). | `gtrack_dynamic_tracker.py` | Tightened gate (`1.5/2.2 m`), `\|Δvx\| <= 1.35 m/s` clamp, `0.80×` coast damping, & `1–2`-miss blind-coast emission cap for lateral/young tracks. |
| **TrackBug #8** | v4 (`177224d`) | Bright metallic light pole (`Onboard ID 7082`, `f=8877..8922`, `29–33.6 dB`) missed by custom tracker at `11.4 m/s`. | `0.474 m/s` Doppler quantization at `11.4 m/s` tripped `foliage_micro_doppler_min_mps = 0.25`; guardrail column-band masking absorbed bright discrete median poles. | `occupancy_grid.py` | Speed-scaled micro-Doppler (`0.25 + 0.04*v_ego`) + high-RCS pole exemption (`excess_snr >= +5.5 dB, log_odds >= 5.0`) recovered pole as `S12896`. |
| **TrackBug #9** | v4+ (`177224d`, Plan `#133`) | Raw DSP Z-axis is inverted (`-Z` for ground/overhead objects); flipping Z initially dropped Stationary Recall `57.2% → 47.5%`. | (a) DSP `dss_data_path.c:3443-3445` computes `TX2 * conj(overlap_az)` instead of `overlap_az * conj(TX2)`, outputting `-sin(el)`; (b) legacy JSON `overhead_z_min_m = 2.4 m` culled `28.1%` of real vehicles (`P50=+1.5 m, P85=+3.1 m`). | `profile.py`, `engine.py`, `replay_benchmark.py` (+ DSP handoff) | `z_sign = -1.0` configurable via JSON/`--z-sign` + polarity sanity guard + `overhead_z_min_m >= 3.85 m` floor. |
| **TrackBug #10** | Plan `#133` | Full 28,176-frame benchmark + MCAP export took `292.3 s` (~5 min). | 4 redundant full-file scans of `1.45 GB` source MCAP + CPU ZSTD re-compression of `4.47M` messages (`163.3 s`) + 7 separate `160×120` grid warps & unused `19,200`-cell `exp()` snapshots/frame (`47.2 s`). | `replay_benchmark.py`, `occupancy_grid.py`, `engine.py` | Single-pass prescan + zero-copy `[0:DataEnd]` MCAP chunk passthrough + stacked `(7,160,120)` grid warp + NumPy PC packer (`3×–5×` faster). |

---

## Table of Contents
1. [TrackBug #1: V-Shaped Dynamic Ghost Streams & Double Ego Subtraction](#trackbug-1-v-shaped-dynamic-ghost-streams--double-ego-subtraction)
2. [TrackBug #2: Silent Stuck CAN IMU & Inverted Phone Gyro Sign](#trackbug-2-silent-stuck-can-imu--inverted-phone-gyro-sign)
3. [TrackBug #3: Near-Field Bumper Reflection & Wall Fragmentation](#trackbug-3-near-field-bumper-reflection--wall-fragmentation)
4. [TrackBug #4: Missing Custom Point Properties in Foxglove PointCloud](#trackbug-4-missing-custom-point-properties-in-foxglove-pointcloud)
5. [TrackBug #5: Narrow-Alley Parked Cars Misclassified Dynamic (`3141–3840`)](#trackbug-5-narrow-alley-parked-cars-misclassified-dynamic-3141-3840)
6. [TrackBug #6: Floating `±30°–36°` Edge Wall Ghosts via Unwindowed Azimuth FFT Sidelobes](#trackbug-6-floating-30-36-edge-wall-ghosts-via-unwindowed-azimuth-fft-sidelobes)
7. [TrackBug #7: Phantom Crossing / Cut-In Ghosts via Lateral Spike & Blind Coasting](#trackbug-7-phantom-crossing--cut-in-ghosts-via-lateral-spike--blind-coasting)
8. [TrackBug #8: Missed High-RCS Metallic Light Pole (`Onboard ID 7082`)](#trackbug-8-missed-high-rcs-metallic-light-pole-onboard-id-7082)
9. [TrackBug #9: Inverted DSP Elevation Z-Axis (`dss_data_path.c`) & Overhead Threshold Culling](#trackbug-9-inverted-dsp-elevation-z-axis-dss_data_pathc--overhead-threshold-culling)
10. [TrackBug #10: 292 s MCAP Export Bottleneck (4× Source Scan & ZSTD Video Re-Compression)](#trackbug-10-292-s-mcap-export-bottleneck-4x-source-scan--zstd-video-re-compression)
11. [Core Custom-Tracker Engineering Guardrails](#core-custom-tracker-engineering-guardrails)

---

## TrackBug #1: V-Shaped Dynamic Ghost Streams & Double Ego Subtraction

### Symptoms
* In initial Phase 2 Foxglove replays, blue dynamic tracks originated near the left/right FOV edges and marched in V-shaped rays straight toward the radar origin `(0, 0)`.
* Real moving lead vehicles drifted backward relative to their own radar points.

### Root Cause Analysis
1. **Double Ego-Motion Subtraction:** `GtrackDynamicTracker` warped track positions by ego displacement AND stored sensor-relative velocities without converting to world velocity, subtracting ego velocity twice on moving frames.
2. **TI 3-TX BPM-MIMO TX2 Phase-Inversion Grating Lobes:** When the AWR1843 3-TX BPM Doppler disambiguator wraps a stationary reflector by `±k × 15.18 m/s` (`π` rad phase error), the TX2 elevation channel inverts by `180°`, projecting ghosts to `|elevation| = 25°–45°` (`z = ±10..40 m`) along fixed azimuth grating rays.

### Solution & Fix
* Converted the 6-state 2-model IMM-EKF (`[px, py, vx_w, vy_w, ax_w, ay_w]`) in [`gtrack_dynamic_tracker.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/gtrack_dynamic_tracker.py) to track **world-frame velocities** (converting back to sensor-relative only in `TrackOutput`).
* Added `MULTIPATH_BPM_GHOST = 5` in [`physics_preprocessor.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/physics_preprocessor.py) flagging points near `±k × 15.18 m/s` folds with `|elev| >= 19°` or extreme sky/underground returns (`|elev| >= 27°` & `z < -5.5 | z > 6.5`).
* Added a world-frame physical displacement consistency guard (`birth_x_warped`, `birth_y_warped`) blocking zero-translation Doppler-aliased walls from ever confirming.

### Verification
* Verified by `test_moving_ego_no_double_subtraction_and_bpm_wall_blocked` and `test_bpm_tx2_grating_lobe_v_line_ghost_rejected` in [`test_perception_core.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/tests/test_perception_core.py).

---

## TrackBug #2: Silent Stuck CAN IMU & Inverted Phone Gyro Sign

### Symptoms
* During sharp turns in `session_20261209_172815`, static occupancy grid cells smeared laterally and parked vehicles briefly broke out as dynamic.

### Root Cause Analysis
* The radar-reported CAN yaw rate silently froze at `0.000 rad/s` even while `can_imu_stuck = False`.
* Both CAN yaw and phone IMU gyro use **CW-positive** sign, opposite to Radar ISO **CCW-positive** (`+X right, +Y forward, +Z up`), and phone gyro carried `18 ms` Exynos FIFO windshield vibration.

### Solution & Fix
* Implemented a silent stuck-CAN-yaw watchdog in [`ego_motion.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/ego_motion.py) that falls back to phone gyro when CAN yaw freezes while phone gyro exceeds threshold.
* Applied `phone_yaw_sign = -1.0` ([`profile.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/profile.py)) and a 0.35 EMA low-pass filter to damp windshield jitter.

### Verification
* Verified empirically on 74 real turning frames and regression-tested in `test_stuck_can_yaw_watchdog_falls_back_to_phone_gyro`.

---

## TrackBug #3: Near-Field Bumper Reflection & Wall Fragmentation

### Symptoms
* A permanent phantom return sat at `y ≈ 0.60 m` directly on the ego bumper.
* Continuous roadside concrete dividers and compound walls shattered into 5–8 separate amber static obstacle boxes.

### Root Cause Analysis
* Near-field bumper/radome energy at `r < 1.35 m` entered dynamic birth clustering.
* Real concrete walls reflect at discrete `1.5–3.0 m` specular intervals, exceeding standard 1-cell (`0.5 m`) 8-connected CCL bridging.

### Solution & Fix
* Masked `r < 1.35 m` self-reflections as `CLUTTER_NOISE` in [`physics_preprocessor.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/physics_preprocessor.py).
* Added a continuous longitudinal column-band guardrail detector (`span_y >= 6.5 m`, `|x| in [1.6, 15.0] m`) and gap-bridging (`±2` cells longitudinal) CCL in [`occupancy_grid.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/occupancy_grid.py).

### Verification
* Confirmed zero bumper ghosts and continuous `CLUTTER_GUARDRAIL` wall rails across 28,176 frames.

---

## TrackBug #4: Missing Custom Point Properties in Foxglove PointCloud

### Symptoms
* In Foxglove Studio, `/radar/custom_point_ownership` only exposed basic coordinates and lacked `motion_class`, `clutter_hint`, `multipath_flag`, `world_vr`, `excess_snr`, and `track_id` coloring attributes.

### Root Cause Analysis
* A refactor of `_build_point_ownership_pc` temporarily omitted the custom packed fields.

### Solution & Fix
* Restored the canonical 28-byte packed schema (`x, y, z, world_vr, excess_snr, track_id, clutter_hint, motion_class, multipath_flag`) in [`replay_benchmark.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/replay_benchmark.py) and later vectorized packing via NumPy structured dtype `_PC_OWNERSHIP_DTYPE`.

### Verification
* Verified all 9 attributes render cleanly in Foxglove Studio and match byte-for-byte in unit/MCAP checks.

---

## TrackBug #5: Narrow-Alley Parked Cars Misclassified Dynamic (`3141–3840`)

### Symptoms
* In `session_20261209_172815` (`video_frame_index 3141–3840`), a narrow alleyway with parked cars, walls, trees, and slowly walking pedestrians showed parked cars being labeled Dynamic.

### Root Cause Analysis
1. **Delayed/Frozen Radar-Echoed CAN Speed:** TLV 5 vehicle speed suffered `≥200 ms` IIR lag and occasional stalls vs. true wheel speed.
2. **Doppler FFT Leakage Tails on Bright Parked Cars:** High-RCS (`25–35 dB`) parked cars smeared across `±2–3` Doppler bins in the exact same `(x, y)` cluster, producing `-1.0..-1.8 m/s` leakage points right beside `|w_vr| <= 0.72 m/s` static core points.
3. **Parallel-Wall `vr ≈ 0` Double Bounce:** Alley wall `↔` ego body multipath maintained constant path length (`vr ≈ 0 m/s`), appearing to pace ego at `+v_ego`.

### Solution & Fix
1. **Direct VCU Wheel Speed + Zero-Lag RANSAC Fusion:** Ingested `/can/VCU_Vehicle_Info3.ETS_VCU_trueWheel_Speed_kph` (fallback `Info1`) directly (`27,931/28,176` frames) with RANSAC reverse-polarity resolution and a stuck-speed watchdog (`ego_motion.py`).
2. **Cluster-Level Static Veto:** Demotes dynamic points with `|w_vr| <= 2.05 m/s` within `0.85 m` of `>=2` bright static anchors or a stronger static peak (`physics_preprocessor.py`).
3. **Faster Static Occupancy Prior:** Lowered mature static mask to `log_odds >= 2.2, hits >= 2.5` (`occupancy_grid.py`).
4. **Parallel-Wall Double-Bounce Filter (`MULTIPATH_PARALLEL_WALL_BOUNCE = 6`):** Flags near-wall `|vr| <= 1.15 m/s, |w_vr| >= 1.6 m/s` points adjacent to walls/guardrails (`physics_preprocessor.py`).

### Verification
* Reduced in-FOV dynamic false-positive evaluations by `14,453` (`83,805 → 69,352`); regression-tested in `test_wheel_speed_reverse_polarity_and_stuck_can_speed_watchdog` and `test_cluster_level_static_veto_and_parallel_wall_bounce_rejected`.

---

## TrackBug #6: Floating `±30°–36°` Edge Wall Ghosts via Unwindowed Azimuth FFT Sidelobes

### Symptoms
* Static walls and roadside trees (`D1100, D1153, D4348, D5072, D5095, D5676, D5677`) appeared as Dynamic tracks hovering fixed near the `±30°–36°` left/right edges of the camera overlay while the vehicle drove forward.

### Root Cause Analysis
* Verified directly in TI DSP source `D:\GITLAB\Radar_MRR_3TX_BPM_HWA\mrr_18xx_dss\dss_data_path.c`: `MmwDemo_XYestimation` runs an **unwindowed** 8-antenna azimuth FFT and skips peaks beyond `maxAllowedBin = 13/32` (`±54.3°`).
* Strong roadside walls at `63°–75°` are clipped out of the search window, so the peak finder locks onto the `-13 dB` sidelobe shifted inward by `Δsin(θ) = ±3/8 = ±0.375` (`70° → 32°`) while stamping the wall's slow `vr` (`-1.5` to `-5.2 m/s`).
* Because the ghost hovers along a fixed edge ray, its actual sensor-frame range rate `dR/dt` (`-0.35..-1.9 m/s`) physically contradicts its own measured Doppler `vr` (`-1.5..-5.2 m/s`).

### Solution & Fix
* Added sensor-frame integrated range-rate vs. Doppler consistency tracking (`cum_dr_meas` vs. `cum_dr_dop`) in [`gtrack_dynamic_tracker.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/gtrack_dynamic_tracker.py).
* For `|az| >= 20°` at `v_ego >= 2.5 m/s`, tests whether `sin(θ_meas) ± {0.375, 0.625, 0.28}` explains `vr` as a stationary roadside wall; if `|v_geom - v_dop| >= 1.10 m/s` or `|v_geom| <= 0.55 |v_dop|`, holds off premature confirmation and terminates the slot at `hits >= 5`.

### Verification
* Cleared floating edge wall dynamic tracks in windows `8870–8930` (`D4348`), `10760–10935` (`D5072/D5095`), and `12775–12845` (`D5676/D5677`); drove In-FOV Dynamic Unmatched FP down from **`71.23%` → `60.09%`** (beating Onboard `66.22%` by `6.13 pp`). Regression-tested in `test_angle_fft_sidelobe_floating_wall_rejected`.

---

## TrackBug #7: Phantom Crossing / Cut-In Ghosts via Lateral Spike & Blind Coasting

### Symptoms
* Stray tracks (`D883, D948, D1094, D4112, D4254, D6032`) spawned near the left road edge and cut straight across the ego lane with no physical vehicle present — posing a false-FCW hazard.

### Root Cause Analysis
* Wide near-range azimuth association gates (`atan2(2.8, r)`) and large initial lateral velocity covariance (`P0[2,2] = 4.5`) allowed a single noisy edge point `1.5–2.5 m` sideways to spike `vx_w` to `±3..9 m/s`.
* When measurements vanished (`num_pts = 0`), the tracker continued emitting `TRACK_STATE_COASTED` blindly for up to `12` frames (`0.60 s`) directly across the ego path.

### Solution & Fix
* Tightened azimuth association gate (`atan2(1.5 / 2.2, r)` tentative/confirmed) and reduced `P0[2,2]` (`4.5 → 2.5`) in [`gtrack_dynamic_tracker.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/gtrack_dynamic_tracker.py).
* Clamped early/single-point lateral velocity jumps (`|Δvx| <= 1.35 m/s`) and damped `vx_w *= 0.80, ax *= 0.50` on missed frames.
* Capped close lateral coasting (`max_coast = 5`) and suppressed downstream emission of young/lateral blind coasts after `1–2` misses while preserving mature road-aligned tracks (`misses <= 8`).

### Verification
* Verified by `test_blind_coasting_and_lateral_cutin_spike_suppressed` and lateral MAE improvement (`0.772 m → 0.741 m`, best on record).

---

## TrackBug #8: Missed High-RCS Metallic Light Pole (`Onboard ID 7082`)

### Symptoms
* At `f = 8877..8922` (`v_ego = 11.4 m/s`), a bright metallic roadside light pole (`29–33.6 dB`, tracked cleanly by Onboard `ID 7082`) was missed by our custom static tracker.

### Root Cause Analysis
1. At `11.4 m/s`, TI's `0.4744 m/s` Doppler bin quantization induces `~0.35–0.45 m/s` ripple on stationary poles, exceeding the fixed standstill `foliage_micro_doppler_min_mps = 0.25`.
2. Continuous median guardrail column-band masking (`wall_mask`) swallowed adjacent discrete bright metallic poles into `CLUTTER_GUARDRAIL`.

### Solution & Fix
* Scaled the foliage micro-Doppler threshold with ego speed (`max(0.25, 0.25 + 0.04 * ego_spd)`) in [`occupancy_grid.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/occupancy_grid.py).
* Exempted isolated high-RCS metallic peaks (`snr_mean >= +5.5 dB` excess SNR & `log_odds >= 5.0`) from `CLUTTER_GUARDRAIL` absorption.

### Verification
* Recovered the light pole cleanly as static track `S12896` (`f = 8896..8924, x = -3.4..-3.2 m, y = 14.0 → 0.2 m`); regression-tested in `test_bright_metallic_light_pole_recovered_at_high_ego_speed`.

---

## TrackBug #9: Inverted DSP Elevation Z-Axis (`dss_data_path.c`) & Overhead Threshold Culling

### Symptoms
* All raw TLV 1 radar points appeared inverted in Z (real ground vehicles at `P50_raw = -1.50 m` underground, overhead signs at negative Z).
* Immediately after flipping `z_sign = -1.0`, Stationary Recall initially dropped from `57.2%` to `47.5%`.

### Root Cause Analysis
1. **DSP Firmware Conjugation Reversal (for DSP Team Handoff):** In `D:\GITLAB\Radar_MRR_3TX_BPM_HWA\mrr_18xx_dss\dss_data_path.c` lines `3443–3445`, the custom 3-TX BPM elevation estimator computes `TX2 * conj(overlap_az)`:
   ```c
   /* BUGGY (lines 3443-3445) -> outputs -sin(el) */
   sumRe += (tx2_re * ovr_re) + (tx2_im * ovr_im);
   sumIm += (tx2_im * ovr_re) - (tx2_re * ovr_im);

   /* REQUIRED DSP FIX (matches TI MmwDemo_XYZestimation lines 3901-3902: overlap_az * conj(TX2)) */
   sumRe += (tx2_re * ovr_re) + (tx2_im * ovr_im);
   sumIm += (ovr_im * tx2_re) - (ovr_re * tx2_im);
   ```
2. **Legacy `overhead_z_min_m = 2.4 m` Override:** After flipping Z upward, real road vehicles have `P50 = +1.50 m, P75 = +2.49 m, P85 = +3.14 m` (`28.1%` above `2.35 m` due to DSP elevation scatter + sensor mount pitch). `RadarSensorProfile.from_json` was loading `2.4 m` from Phase 1's pre-flip JSON and erasing parked cars as `CLUTTER_OVERHEAD_SIGN`.

### Solution & Fix
* Added configurable `z_sign: float = -1.0` in [`profile.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/profile.py) (`z_trust_model.z_sign`), applied at entry in [`engine.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/engine.py) and `_build_point_ownership_pc` in [`replay_benchmark.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/replay_benchmark.py) (`--z-sign` CLI override + first-200-frame polarity mismatch warning).
* Enforced `overhead_z_min_m >= 3.85 m` in `profile.py` (`from_json` and default) so only true overhead gantries (`>= 3.85 m` above bumper within `12 m`) are suppressed.
* **Future DSP Flash Action:** Once the DSP team applies the 1-line `sumIm` fix above and flashes new firmware, pass `--z-sign 1.0` (or update `z_trust_model.z_sign = 1.0`) for new sessions while keeping `-1.0` for legacy recordings.

### Verification
* Verified `/radar/custom_point_ownership` renders `+Z up` (`median = +3.99 m` in `f = 8875..8920`) and `test_dsp_z_sign_inversion_overhead_vs_ground_vehicle` passes.

---

## TrackBug #10: 292 s MCAP Export Bottleneck (4× Source Scan & ZSTD Video Re-Compression)

### Symptoms
* Running `replay_benchmark.py --export-mcap` on `session_20261209_172815` (`28,176` frames, `4.47M` MCAP messages) took `292.3 s` (~5 min).

### Root Cause Analysis
1. **4 Redundant Source MCAP Scans (`~75 s`):** `_load_direct_wheel_speeds_from_mcap` scanned the `1.45 GB` MCAP twice, then `export_dual_tracker_mcap` scanned it a 3rd time for `/radar/points` timestamps and a 4th time to stream all `4,471,711` messages.
2. **Unnecessary ZSTD Re-Compression of H.264 Video (`~120 s`):** Re-writing all `4.47M` messages via `add_message` re-compressed `1.42 GB` of already-compressed H.264 chunks on CPU.
3. **Occupancy Grid Per-Frame Waste (`47.2 s`):** `StaticOccupancyGrid` ran 7 separate `160×120` `np.where` warps and computed `19,200` `exp()` sigmoid snapshots on every frame even when `grid_stride = 4` discarded 75% of them.

### Solution & Fix
* **Zero-Copy MCAP Chunk Passthrough (`replay_benchmark.py`):** Copies `[0 : DataEnd]` verbatim in 8 MB blocks (~2 s), seeds `RawWriter` with original `Summary`/`ChunkIndex`/`AttachmentIndex`/`Statistics`, appends only the 3 new custom channels (`63k` msgs), and writes an updated `Summary` + `Footer`. Added `--export-overlay-mcap` for `~2 s` custom-only sidecars and vectorized `_build_point_ownership_pc` via NumPy structured dtype `.tobytes()`.
* **Single-Pass Source Prescan:** Collapsed Passes 1–3 into one `_prescan_source_mcap(...)` call decoding only CAN payloads.
* **Stacked Contiguous Grid Tensor + Lazy Snapshots (`occupancy_grid.py`, `engine.py`):** Packed the 7 grid channels into `(7, 160, 120)` with a single C-level `np.take` warp and `build_grid_snapshot` gating.

### Verification
* Verified bit-equivalent scorecard metrics, valid MCAP summary/index readability, and `3×–5×` end-to-end speedup (recorded in Walkthrough #133).

---

## TrackBug #11: Calibrated Scene Classifier Gaps (`FOLIAGE_CURB`, `S11405`, Late `POLE_EXEMPT`, `W9404`, `S14373`)

### Symptoms
* In field drive `session_20261216_165154`, sparse/porous roadside foliage triggered `S*` (`S11285`) or vanished outside dense canopies; building corners outside `WALL` boundaries spawned `S11405`; metallic poles only triggered close to ego (`~8 m`); and slow crossing pedestrians (`W9404`, `S14373`) smeared into static tracks or false walls.

### Solution & Fix
* Calibrated 6-feature structural fingerprints via [`calibrate_scene_priors.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/calibrate_scene_priors.py) against [`scenario_manifest_20261216_165154.json`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/reports/phase2_benchmarks/scenario_manifest_20261216_165154.json) → [`scene_structure_profile.json`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/reports/phase2_benchmarks/scene_structure_profile.json) (`11/11` scenario scorecard pass including `session_20261209_172815`).
* Added dedicated `FOLIAGE_CURB` (`F1..`), `S11405` oblique corner absorption, mid-range (`>= 12 m`) `POLE_EXEMPT` rescue, `W9404` crossing-wake guard, `S14373` zero-Doppler VRU association, and OBB priority deduplication (`HARD_GUARD > BUILDING > WALL > ROAD_OBJECT > FOLIAGE_CURB`) across Python & C++17.

---

## TrackBug #12: Corridor Yaw Over-Curving, Static Forward Length, & `D3106` / `D75` Standstill Leaks

### Symptoms
* Drivable corridor ribbon had static `30 m` lookahead on phone, over-bent during slight turns (`gyroRates[2]` vs landscape `gyroRates[0]`), and shrank forward reach prematurely for close side walls.
* Standstill oncoming trucks (`D3106`) hijacked the stuck-CAN speed watchdog; roadside trees (`D75`) drifted into confirmed `D*` during brief accelerations and lingered motionless.

### Solution & Fix
* Implemented `compute_drivable_freespace(...)` across Python & C++17 with narrow-first lateral squeezing (`±0.85 m` / `1.70 m` minimum passable width) before forward truncation; clamped corridor curvature (`±0.015 m⁻¹`, `max(ego_spd, 4.5)`, `0.04 rad/s` deadband, tangent-linear `> 30 m`) and corrected Android landscape gyro yaw axis (`gyroRates[0]`) in [`RadarViewModel.kt`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/RadarViewModel.kt).
* Added `legit_zero` + `zupt_hold` standstill anchoring in [`ego_motion.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/ego_motion.py) / [`ego_motion.cpp`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/cpp/radar_perception_core/src/ego/ego_motion.cpp) (`D3106` fix) and unified `stationary_streak` pruning across hit & coasted frames in GTRACK (`D75` fix).

---

## TrackBug #13: Dual-Path `D* ↔ S*` Overlap & Runaway Static-to-Dynamic Promotion Flood (`D590`, `D1603`, `D2600`, `D8723`)

### Symptoms
* Moving trucks spawned trailing `S*` / `ROAD_OBJECT` wakes behind their dynamic boxes (`1.5 m` centroid circle was too small for 8–12 m vehicles).
* Conversely, in `session_20261216_165154`, **`15,959` `D*` frames** (`571` pure-static `D*` TIDs: `D590`, `D1059`, `D1100`, `D1353`, `D1603`, `D1942`, `D2600`, `D2601`, `D3831`, `D6427`, `D8723`, `D753`, `D599`, `D997`) locked onto stationary walls, poles, and parked cars with `mc = 0` (`world_vr ≈ 0`), creating `3,458` `D*↔S*` and `13,124` `D*↔SceneAnalyzer` overlaps.

### Root Cause Analysis
1. `S* → D*` promotion (`age >= 4 && disp_tot >= 0.85 m`) fired **`692` times in `4,000` frames** during `5–9 m/s` cruise from longitudinal facet-sliding, CAN lag, and `2.25 m` cluster hops; promoted tracks then fed permanently on `MOTION_STATIC` points and were exempted from `full_stop_handoff`.
2. GTRACK lacked an active veto when DOGMa / SceneAnalyzer confirmed `WALL`, `BUILDING`, `FOLIAGE_CURB`, `POLE_EXEMPT`, `S*`, or `HARD_GUARD` underneath an ambiguous (`low world_spd`) `D*` track.

### Solution & Fix
* **Part A Zero-Overlap Single-Owner Architecture ([engine.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/engine.py), [engine.cpp](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/cpp/radar_perception_core/src/engine.cpp), [occupancy_grid.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/occupancy_grid.py), [occupancy_grid.cpp](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/cpp/radar_perception_core/src/grid/occupancy_grid.cpp)):**
  * Moving `D*` tracks (`world_spd >= 1.50 m/s`, or `>= 0.65 m/s` for compact `VRU`) claim low-Doppler points inside their predicted OBB (`+0.55 m`), carve DOGMa `log_odds`/`hits` inside OBB (`+0.45 m`), and suppress overlapping `S*` and `ROAD_OBJECT`/`HARD_GUARD` boxes with full OBB mutual exclusion + clean `D* ↔ S*` state handoffs.
* **Tight Promotion Gate & DOGMa Static Dominance Veto ([gtrack_dynamic_tracker.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/gtrack_dynamic_tracker.py), [gtrack_manager.cpp](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/cpp/radar_perception_core/src/tracking/gtrack_manager.cpp)):**
  * Restricted `S* → D*` promotion strictly to slow/creep speeds (`<= 3.5 m/s`), `1.5 <= y <= 22 m`, `ZONE_DRIVABLE_ROAD`, compact targets (`< 3.0 m`), smooth match (`<= 0.85 m`), and lateral-dominant displacement (`|disp_x| >= 1.15 |disp_y|`, `|vx_est| >= 0.70 m/s`), dropping promotions `692 → 24` in the first `2,500` frames while preserving crossing pedestrian `S14373`.
  * Added `classify_static_overlap` + active DOGMa Static Dominance Pruner + `promoted_no_dyn_streak` rapid kill (`>= 8` non-dynamic low-speed frames) so DOGMa & SceneAnalyzer always win static/dynamic ambiguity.

### Verification (Full 43,150-Frame Drive `session_20261216_165154`)
* Static-only `D*` frames dropped **`15,959 → 362` (−97.7%)**; pure-static `D*` TIDs dropped **`571 → 51` (−91.1%)**; `D*↔S*` overlaps dropped **`3,458 → 260` (−92.5%)**; `D*↔SceneAnalyzer` overlaps dropped **`13,124 → 2,210` (−83.2%)**.
* All **`32/32`** Python unit + C++17 parity tests pass (`max|dvy| = 0.00000 m/s`, `0.241 ms/frame` C++ vs `3.943 ms/frame` Python).

---

## Core Custom-Tracker Engineering Guardrails

1. **Always Track World-Frame Velocities in Dynamic EKF:** Store `[px, py, vx_w, vy_w, ax_w, ay_w]` and convert to sensor-relative only at output to prevent double ego-motion subtraction.
2. **Never Trust Raw DSP Elevation Z Without Trust Weighting & Polarity Control:** Always multiply raw Z by `profile.z_sign` (`-1.0` pre-patch, `+1.0` post-patch), keep `overhead_z_min_m >= 3.85 m`, and exclude Z from 2D Polar DBSCAN.
3. **Prefer Direct VCU CAN Wheel Speed Over Radar-Echoed TLV 5 Speed:** Always align `/can/VCU_Vehicle_Info3` (fallback `Info1`) with RANSAC polarity resolution and a frozen-speed watchdog.
4. **Enforce Physical Range-Rate (`dR/dt`) vs. Doppler Consistency:** Every real reflector obeys `dR_sensor/dt == vr`; persistent mismatch at `|az| >= 20°` exposes unwindowed azimuth-FFT sidelobe wall ghosts (`Δsin(θ) = ±3/8`).
5. **Never Emit Long Blind Coasting Tracks Across the Ego Corridor:** Clamp single-hit lateral velocity spikes (`|Δvx| <= 1.35 m/s`), damp `vx_w` on misses, and cap downstream emission of young/lateral blind coasts to `1–2` frames to protect FCW.
6. **Scale Micro-Doppler Foliage Gates With Ego Speed & Protect High-RCS Metallic Peaks:** Fixed `0.25 m/s` gates fail above `8 m/s` due to `0.474 m/s` Doppler bin quantization; exempt compact `>= +5.5 dB` excess-SNR poles from guardrail masking.
7. **Use Zero-Copy Chunk Passthrough for Large MCAP Channel Injection:** Never decompress and re-ZSTD-compress `1+ GB` H.264/CAN source MCAPs when appending new channels.
8. **Single-Owner `D* ↔ S*` Arbitration (Trust DOGMa in Ambiguity):** Only genuinely moving `D*` tracks (`world_spd >= 1.50 m/s`, or `>= 0.65 m/s` for compact crossing VRUs) claim points & carve DOGMa; any ambiguous low-world-speed `D*` overlapping confirmed `WALL`/`BUILDING`/`FOLIAGE_CURB`/`POLE_EXEMPT`/`S*` is pruned in favor of DOGMa.
