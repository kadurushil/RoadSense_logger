# TI AWR1843BOOST Empirical Radar Point-Cloud Characterization Report

- **Generated (UTC):** `2026-12-23T08:59:39.118491+00:00`
- **Firmware (TLV 7):** DSS `3.6.2`, MSS `1.0.0`, Tracker `1.1.8` (Q=7, step=0.007812 m)
- **Sessions Analyzed:** `3` (`15,886` radar frames total; `0` Vision-matched sessions)

## 1. Key Empirical Findings & Confirmed DSP Quirks

1. **Far-Field Z-Axis Scatter:** Empirical $\sigma_z(R) \approx 0.05 + 0.1359 R$ m. Reliable Z-trust cutoff: **`10.7 m`**. Onboard 3D `myDBSCAN` (`dx²+dy²+dz² <= 9`) shatters **`23.2%`** of 2D-close point pairs (`0.0%` on Vision-confirmed same-object pairs).
2. **Standstill Jitter vs. Onboard 0.05 m/s Gate:** Across `5` standstill segments (`13,292` frames), **`64.7%`** of static points exceed onboard's `0.05 m/s` gate! Empirical standstill P95=`0.469` m/s, P99.5=`1.422` m/s. Recommended static Doppler floor: **`0.650 m/s`**.
3. **Antenna Gain Roll-Off & RCS Scaling:** Fitted azimuth roll-off $k_{az} = 23.45$ dB/rad², boresight SNR slope = `-6.2` dB/decade (vs. -40 dB/dec theoretical).
4. **Multipath & Destructive Row Filter:** Onboard `detectAndFilterReflections.py` (2 m Y-row + `|dv| < 0.5`) falsely collides **`0`** distinct Vision-confirmed real-object pairs (`0.0%` of same-row pairs). Calibrated sidelobe gate requires `ΔSNR >= 10.0 dB`.
5. **Ego-Motion Tiering:** Pure-Radar Doppler RANSAC vs. VCU CAN moving error P50=`0.273` m/s, P90=`0.491` m/s. Phone IMU vs. CAN yaw correlation = `0.5046` (MAE=`2.77` deg/s).
6. **Onboard TLV 3 Baseline Audit:** Standstill mean stationary tracks/frame = **`0.144`** (vs. `1.149` moving); track churn (`< 10` frames) = **`58.8%`**; Vision Recall: `0-20m=None%`, `20-40m=None%`, `40-70m=None%`; In-FOV Unmatched FP = **`None%`**.

## 2. Test 0 Vision-Guided Class × Range Matrix (Large Far vs. Small Near)

| Class | Range Bin | Instances | Pts (P50) | Raw RCS P50 (dB) | SNR P50 (dB) | Extent XY P50 (m) | Z Std P50 (m) |
|---|---|---:|---:|---:|---:|---:|---:|

## 3. Diagnostic Visualizations

![01_z_trust_and_3d_shatter.png](01_z_trust_and_3d_shatter.png)
![02_standstill_jitter_profile.png](02_standstill_jitter_profile.png)
![03_antenna_rolloff_and_rcs.png](03_antenna_rolloff_and_rcs.png)
![04_vision_class_x_range_matrix.png](04_vision_class_x_range_matrix.png)
![05_multipath_and_row_collision.png](05_multipath_and_row_collision.png)
![06_ego_residuals_and_tlv3_audit.png](06_ego_residuals_and_tlv3_audit.png)
