# Radar Sensor Characterization & Classifier Training — Technical Deep-Dive

> **Document Purpose:** Complete engineering guide explaining **how** the RoadSense radar physics profile (`radar_sensor_profile.json`) was empirically learned from real field data, how each parameter drives the custom tracker and multipath/clutter classifiers, and how to defend these numbers in a team review.  
> **Navigation Hub:** [`00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md`](00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md)  
> **Companion Documents:**  
> - Runtime Tracker Architecture: [`Dual_Path_DOGMa_Tracker_Architecture_Deep_Dive.md`](Dual_Path_DOGMa_Tracker_Architecture_Deep_Dive.md)  
> - Scene Analyzer Training & Pitch Guide: [`03_Scene_Analyzer_Classifier_Training_and_Presentation_Guide.md`](03_Scene_Analyzer_Classifier_Training_and_Presentation_Guide.md)  
> - Field Scenario Evidence Log: [`01_DOGMa_Scene_Classifier_Training_and_Calibration_Guide.md`](01_DOGMa_Scene_Classifier_Training_and_Calibration_Guide.md)  
> **Pipeline Codebase:** `tools/radar_characterization/` (`run_characterization.py`, `analyzers.py`, `vision_radar_profiler.py`, `profile_builder.py`)  
> **Published Artifact:** [`app/src/main/assets/radar_sensor_profile.json`](../../app/src/main/assets/radar_sensor_profile.json)  
> **Last Updated:** 2026-12-19  

---

## 1. Core Thesis: Physics-First Calibration Over Blind Guessing

Traditional radar trackers rely on hand-tuned magic constants copied from datasheet examples. Those constants break immediately on real Indian roads because they ignore:
1. **Firmware-specific quantization & DSP quirks** (e.g., inverted elevation `Z`, Doppler folding at $\pm 15.18\text{ m/s}$, `Q7` fixed-point steps).
2. **Real antenna gain roll-off** across azimuth ($\pm 60^\circ$) and empirical range-CFAR SNR decay.
3. **Real multipath & foliage signatures** in tight alleys, underpasses, and tree-lined corridors.

Instead of manually clicking radar points, RoadSense uses an automated **34-session empirical characterization pipeline** combining **standstill captures, dynamic drives, CAN/IMU ground truth, and Vision (YOLO26) 3D bounding boxes**:

```mermaid
flowchart LR
    D1["34 Field Sessions\n(501,583 Radar Frames)"] --> R["session_reader.py\n(Raw TLV1/TLV3/TLV5 + CAN/IMU)"]
    D2["9 Vision-Matched MCAPs\n(YOLO26 3D Boxes)"] --> V["vision_radar_profiler.py\n(Class × Range Priors)"]
    R --> A1["analyzers.py:\nStandstill Polar Jitter & Z-Trust"]
    R --> A2["analyzers.py:\nAntenna Gain LUT & Range-CFAR"]
    R --> A3["analyzers.py:\nClutter Zoo & Multipath Gates"]
    R --> A4["analyzers.py:\nOnboard TLV 3 Failure Audit"]
    A1 --> P["profile_builder.py\n-> radar_sensor_profile.json"]
    A2 --> P
    A3 --> P
    A4 --> P
    V --> P
    P --> E1["Python Reference Engine"]
    P --> E2["Shared C++17 Core\n(PC DLL + Android NDK)"]
```

### 1.1 Dataset Provenance (`radar_sensor_profile.json`)
| Metric | Measured Value |
| :--- | :--- |
| **Sensor & Firmware** | TI `AWR1843BOOST` (`TI_AWR1843BOOST_CustomMRR`, `dss_version 1.0.0`, `Q7` step `0.007812 m`) |
| **Total Sessions Analyzed** | **34** real field sessions (`20260911` – `20261210`) |
| **Total Radar Frames** | **501,583** frames (~6.9 hours of real driving @ 20 Hz) |
| **Vision-Matched Sessions** | **9** sessions with synchronized `*_with_vision.mcap` / `*_vision_tracks.json` |

---

## 2. How Each Radar Physics Model Was Learned

### 2.1 Polar Measurement Noise & Static Doppler Gate (`analyze_standstill_jitter`)
During confirmed **standstill frames** (`|v_CAN| < 0.14 m/s`, stationary IMU), every static reflector has true velocity $v_{\text{true}} = 0$ and constant $(r, \theta, z)$. Any frame-to-frame variation across repeated hits of the same physical reflector is **pure sensor measurement noise**.

**Learned Values (`polar_noise_model`):**
| Parameter | Value | How It Is Used in the Tracker |
| :--- | ---: | :--- |
| `sigma_r_m` | **`0.05 m`** | Radial measurement variance $R_r = \sigma_r^2$ in the IMM-EKF & Polar DBSCAN |
| `sigma_theta_deg_boresight` | **`0.466°`** | Azimuth variance scaled by $1/\cos^4\theta$ (`sigma_theta_sec2_coeff = 1.0`) off-boresight |
| `sigma_vr_mps_floor` | **`0.328 m/s`** | Velocity measurement noise floor (matches Doppler FFT bin quantization) |
| `static_doppler_99p5_mps` | **`0.65 m/s`** | 99.5th percentile stationary jitter — points below this never birth moving tracks |
| `moving_world_vr_static_gate_mps` | **`1.10 m/s`** | Hysteresis gate while moving (accounts for subtle CAN/IMU residual error) |

*Why this matters to the team:* Rather than guessing `"maybe 0.5 m/s or 1.5 m/s"`, our static/dynamic separation gate is backed by the **measured 99.5th percentile jitter across half a million frames**.

---

### 2.2 Elevation (`Z`) Trust Model & Hardware Sign Fix (`analyze_z_trust_vs_range`)
By regressing the empirical vertical spread $\sigma_z(R)$ of ground-level static reflectors vs. range:
- `sigma_z0_m = 0.3837 m` (intercept at $R = 0$)
- `sigma_z_per_meter_range = 0.115 m/m` (error grows linearly with distance—e.g., $\pm 2.7\text{ m}$ at $20\text{ m}$!)
- `reliable_max_range_m = 10.0 m` (trust weight decays as $w_z(R) = e^{-(R/R_{\max})^2}$)
- **`use_z_in_dbscan = false`:** Proven mathematically that including noisy $Z$ inside DBSCAN fragments real cars and trucks into multiple vertical clusters at $> 10\text{ m}$.
- **DSP Elevation Sign Discovery (`z_sign = -1.0`):** In TI's `MRR_3TX_BPM_HWA` (`dss_data_path.c`), the TX2 elevation phase dot-product outputs $-\sin\theta_{\text{el}}$, inverting all $Z$ coordinates. Our pipeline normalizes `zr_up = -zr` at Stage 1 before any overhead gantry or height calculation runs.

---

### 2.3 Empirical Range-CFAR SNR & Two-Way Azimuth Gain LUT (`analyze_rcs_and_antenna_pattern`)
Raw radar SNR drops with both **range** and **off-boresight azimuth angle**. Comparing a tree at $5^\circ$ vs. a car at $45^\circ$ using raw SNR fails badly.

Our pipeline extracts stationary reference reflectors across all 34 sessions and fits:
1. **Empirical Range Decay:** `empirical_snr_vs_log10r_slope_db_per_dec = -3.06 dB/decade` (note: far flatter than theoretical free-space $-40\text{ dB/dec}$ because the TI DSP applies Range-CFAR noise-floor tracking internally!).
2. **Parabolic Gain Fit:** `fit_k_az_db_per_rad2 = 9.102 dB/rad²`, `boresight_ref_rcs_db = 74.572 dB`.
3. **25-Point Empirical Two-Way Azimuth Gain LUT (`-60°` to `+60°`, step `5°`):**

| Azimuth (`deg`) | `-60` | `-50` | `-40` | `-30` | `-20` | `-10` | `0` | `+10` | `+20` | `+30` | `+40` | `+50` | `+60` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Gain (`dB`)** | `-3.65` | `-8.66` | `-6.72` | `-7.83` | `-6.01` | `-1.01` | **`0.00`** | `+0.50` | `-1.54` | `-5.55` | `-6.46` | `-7.79` | `-4.59` |

*(Full 25-point LUT stored in `radar_sensor_profile.json` lines 80–133.)*

With this LUT, Stage 1 computes **range- and angle-invariant `excess_snr_db`**, which allows DOGMa and `TrackPromotionGate` to cleanly distinguish a metallic car or light pole from diffuse foliage at **any** angle.

---

### 2.4 Clutter Zoo & Foliage Separation (`analyze_clutter_zoo`)
Using Fisher-ratio separability across labeled clutter types vs. solid targets:
- `rcs_foliage_upper_db = 60.45 dB`
- `rcs_signboard_specular_db = 80.0 dB`
- `foliage_snr_temp_std_min_db = 2.58 dB` (frame-to-frame amplitude scintillation of swaying leaves; variance threshold `≈ 7.0 dB²`)
- `foliage_micro_doppler_min_mps = 0.262 m/s` (broadened Doppler ripple from wind-blown branches)

---

### 2.5 Multipath Geometric Gates (`analyze_multipath_signatures`)
Instead of deleting suspicious points blindly, the pipeline mines repeating geometric ghost patterns behind real reflectors:
- **Azimuth Sidelobe:** `dr <= 0.8 m`, `dvr <= 0.35 m/s`, `daz >= 8.0°`, `dsnr >= 10.0 dB` below primary peak.
- **Double Bounce:** `dr <= 1.5 m`, `dvr <= 0.6 m/s`, `daz <= 6.0°`.
- **Target Wake (behind moving vehicles):** `1.0 m <= behind <= 7.0 m`, `daz <= 3.5°`, `dsnr >= 6.0 dB`.

---

## 3. Vision-Matched Class × Range Priors (`vision_radar_profiler.py`)

Across **9 synchronized Vision-matched sessions**, every raw radar point falling inside a YOLO26 3D bounding box is automatically aggregated by **object class × range bin**—creating tens of thousands of zero-manual-effort radar signatures!

Measured samples from `app/src/main/assets/radar_sensor_profile.json`:

| Class | Range Bin | `n_instances` | Median Points | `rcs_raw` P25 / P50 / P75 (dB) | Median XY Extent (m) | Median SNR Std (dB) |
| :--- | :--- | ---: | ---: | :---: | ---: | ---: |
| **`truck_bus`** | `0–15 m` | 9,457 | 4.0 | `56.9 / 61.3 / 65.4` | `3.09 m` | `3.74` |
| **`truck_bus`** | `15–30 m` | 5,936 | 4.0 | `69.1 / 73.4 / 77.8` | `3.41 m` | `4.11` |
| **`truck_bus`** | `30–50 m` | 1,321 | 4.0 | `78.9 / 81.7 / 84.8` | `6.62 m` | `3.03` |
| **`car`** | `0–15 m` | 13,467 | 3.0 | `56.2 / 60.1 / 64.0` | `2.29 m` | `3.33` |
| **`car`** | `15–30 m` | 7,829 | 2.0 | `68.1 / 72.0 / 75.9` | `2.21 m` | `3.38` |
| **`car`** | `30–50 m` | 4,385 | 2.0 | `78.4 / 81.6 / 85.0` | `2.87 m` | `2.94` |
| **`two_wheeler`** | `0–15 m` | 4,866 | 2.0 | `57.0 / 61.4 / 64.7` | `1.47 m` | `3.77` |

**Key Engineering Insights for Presentation:**
1. Notice how a **car** drops from `3` points at `0–15 m` to **`2` points at `15–50 m`**, and a **two-wheeler** has median **`2` points** even at close range. That is why our custom tracker uses **Polar 2D DBSCAN** (which respects angular beam widening with range) and preserves in-path low-point targets (`±2.2 m`).
2. `extent_xy` separates `two_wheeler` (`~1.47 m`) vs. `car` (`~2.29 m`) vs. `truck_bus` (`~3.09–6.62 m`) cleanly and directly informed our Stage 2D `PARKED_VEHICLE` size gate (`maj >= 2.8 m, min >= 1.2 m, area >= 3.5 m²`).

---

## 4. How to Re-Run Characterization on New Logs

```powershell
# Re-run full empirical characterization & regenerate radar_sensor_profile.json
C:\Users\rakadu1.AHEAD\.conda\envs\roadsense-mcap\python.exe -m tools.radar_characterization.run_characterization `
  --logs-dir logs `
  --mcap-dir tools\vision\output\mcap `
  --vision-dir tools\vision\output\json `
  --out-dir tools\radar_characterization\output
```

*(Note: After updating `radar_sensor_profile.json`, copy it into `app/src/main/assets/radar_sensor_profile.json` so the Android C++17 native engine uses the exact same calibrated physics profile as PC.)*
