# Walkthrough #131: Phase 1 — AWR1843 Point-Cloud Characterization & Day-0 Fleet Findings

> **Document ID:** `131` | **Plan Reference:** [`131_plan_phase1_radar_pointcloud_characterization.md`](131_plan_phase1_radar_pointcloud_characterization.md)  
> **Parent Roadmap:** [`130_plan_radar_characterization_and_custom_perception_tracker.md`](130_plan_radar_characterization_and_custom_perception_tracker.md)  
> **Status:** **COMPLETE & VERIFIED** (Automated Unit Tests `3/3 OK` + Full `34/34` Real-Fleet Day-0 Sweep)

---

## 1. What Was Built

All Phase 1 deliverables were created cleanly on the PC with **zero changes to Android app code**:

| File | Purpose |
| :--- | :--- |
| `tools/radar_characterization/session_reader.py` | Dual-mode loader reading raw `radar_frames.bin` (TLV 1–7 bit-exact parity with `RadarTlvDecoder.kt`), 200 Hz `imu_frames.csv`, `gnss_fixes.csv`, `radar_camera_calib.json`, nested `D:\Work\Android_logs` archives, and Vision-enriched `*_with_vision.mcap` (with ROS FLU → Radar ISO conversion) paired with `*_vision_tracks.json`. |
| `tools/radar_characterization/projection.py` | Exact vectorized NumPy 1:1 port of `SpatialProjectionEngine.kt` (`R_roll * R_pitch * R_yaw`) with reliable camera HFOV masking (`OUT_OF_CAM_FOV` isolation). |
| `tools/radar_characterization/vision_radar_profiler.py` | **Test 0 Vision-Guided Profiler**: tri-anchor (`ground`, `radar-plane`, `upper-body`) 2D `bbox_2d` frustum matching + quadratic range gate, Class × Range signature matrices, onboard 3D `myDBSCAN` Z-shatter audit, onboard 2 m Y-row collision audit, and `.npz` auto-labeled point export. |
| `tools/radar_characterization/analyzers.py` | 7 empirical physics analyzers (Z-trust curve, standstill jitter, azimuth antenna roll-off LUT, Clutter Zoo separability, multipath $\Delta\text{SNR}$ geometry, Pure-Radar RANSAC & Phone IMU vs. VCU CAN, and onboard TLV 3 failure audit). |
| `tools/radar_characterization/profile_builder.py` | Synthesizes empirical measurements into compact, firmware-bound **`radar_sensor_profile.json`** (~3 KB parametric curves + 25-point antenna LUT + Class × Range prior LUT). |
| `tools/radar_characterization/report_generator.py` | Generates 6 high-resolution dark-theme PNG charts, `radar_behavior_report.md`, and self-contained `radar_behavior_report.html`. |
| `tools/radar_characterization/run_characterization.py` | Single CLI orchestrator supporting `--session`, `--fleet`, `--archive-dir`, `--vision-dir`, `--mcap-dir`, `--clutter-manifest`, and `--export-npz`. |
| `tools/radar_characterization/tests/test_characterization.py` | Automated unit, projection-parity, and synthetic parameter-recovery test suite (`3/3` passing). |
| `intel/RADAR_PROCESSING/RADAR_CHARACTERIZATION_TEST_PROTOCOL.md` | Concise field runbook for Tests 0–6 and `clutter_manifest.json` ingestion. |

---

## 2. Verification & Day-0 Real-Fleet Sweep Summary

### Automated Unit & Synthetic Recovery Tests
```powershell
conda run -n roadsense-mcap python -m unittest discover -s tools/radar_characterization/tests -v
# Ran 3 tests in 1.186s — OK
```
Verified TLV 1/3/5/7 binary decoding parity, `SpatialProjectionEngine.kt` projection parity, and synthetic recovery of $\sigma_z(R)$, standstill Doppler jitter, antenna roll-off $k_{\text{az}}$, Vision dual-domain matching, and `radar_sensor_profile.json` generation.

### Full 34-Session Real-World Day-0 Sweep (`logs/` + `D:\Work\Android_logs` + `tools/vision/output/`)
```powershell
conda run -n roadsense-mcap python tools/radar_characterization/run_characterization.py `
    --fleet logs/ --archive-dir D:\Work\Android_logs `
    --vision-dir tools/vision/output/json/ --mcap-dir tools/vision/output/mcap/ `
    --out-dir reports/phase1_day0_baseline --export-npz
```
- **Dataset Scale:** **`34/34` unique sessions** (`0` skips), **`501,583` radar frames** (~7.0 hours of real AWR1843 driving), including **`9` Vision-matched sessions** (`191,834` synced radar+vision frames), processed in **87.8 s**.
- **Generated Deliverables:** `reports/phase1_day0_baseline/radar_sensor_profile.json`, `radar_behavior_report.md`, `radar_behavior_report.html`, 6 PNG diagnostic charts, and `test0_autolabeled_points_sample.npz`.

---

## 3. Empirical AWR1843BOOST Findings (501,583 Real Frames)

| Quirk / Metric | Empirical Measurement | Direct Implication for Phase 2 Custom Tracker |
| :--- | :--- | :--- |
| **1. `snr_db` Is Already Range-CFAR Normalized** | Boresight `snr_db` drops only **`-3.1 dB/decade`** (vs. `-40 dB/decade` theoretical). Blindly adding `+40 log10(R)` inflates a 60 m pedestrian to `88.5 dB` while a 10 m truck is `61.3 dB`. | **Critical Discovery:** Use **empirical range- & azimuth-normalized excess SNR** (`snr_db - snr_bg(R, theta)`) instead of textbook `+40 log10(R)`! |
| **2. Far-Field Z-Noise Shatters 3D DBSCAN** | $\sigma_z(R) \approx 0.38 + 0.115 R\text{ m}$. Onboard 3D `myDBSCAN` shatters **`20.5%`** of all 2D-close point pairs (`10.3%` on Vision same-object pairs, reaching **`28.3%`** at 50–80 m). | **Completely drop `z` from DBSCAN clustering.** Use Z *only* inside `< 10–12 m` with inverse-variance weighting for overhead-gantry / signboard separation. |
| **3. Standstill Doppler Quantization vs. Ultra-Tight Range** | Across `525` standstill segments (`95,145` frames), **`53.4%`** of static points exceed onboard's `0.05 m/s` gate. Persistent static cells show **`σ_R = 0.002 m`** and `σ_az = 0.465°`, while Doppler jumps discretely to **`σ_vr = 0.345 m/s`** (P50) due to Doppler FFT bin quantization. | Replace onboard's `0.05 m/s` stop gate with **`0.55–0.65 m/s`** + multi-frame spatial displacement consistency. |
| **4. Sparse Point Counts Beyond 15 m Kill `minPts = 3`** | Median `car` drops to **`2.0 pts`** (`15–80 m`); `two_wheeler`/`person` drops to **`1.0 pt`** (`30–80 m`). | **Confirms GTRACK Point-to-Track Allocation** (retaining tracks on **1–2 points**) + **2D Polar DBSCAN (`minPts = 2`)** + **Multi-Frame Static Occupancy Grid**. |
| **5. Destructive Onboard 2 m Y-Row Multipath Filter** | Onboard `detectAndFilterReflections.py` falsely collides **`1,780`** distinct Vision-confirmed real-object pairs (**`33.3%`** of same-row pairs). | Replace with non-destructive geometric multipath tagging requiring tight $\Delta R, \Delta v_r$ **AND** $\Delta\text{SNR} \ge 10\text{–}13\text{ dB}$. |
| **6. Onboard TLV 3 Baseline Score & Ego RANSAC** | Standstill stationary tracks/frame = **`0.054`**, track churn `< 10` frames = **`42.5%`**, Vision recall = **`46.9%` (`0–20 m`) → `30.2%` (`20–40 m`) → `23.6%` (`40–70 m`)**, In-FOV unmatched FP = **`77.55%`**. Pure-Radar RANSAC achieves **`0.221 m/s` P50** (`0.8 km/h`) vs. VCU CAN. | Clear quantitative baseline to beat in Phase 2 (`Plan #132`). |
