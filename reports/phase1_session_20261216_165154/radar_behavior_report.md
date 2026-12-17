# TI AWR1843BOOST Empirical Radar Point-Cloud Characterization Report

- **Generated (UTC):** `2026-12-16T12:48:04.384128+00:00`
- **Firmware (TLV 7):** DSS `3.6.2`, MSS `1.0.0`, Tracker `1.1.8` (Q=7, step=0.007812 m)
- **Sessions Analyzed:** `1` (`43,150` radar frames total; `1` Vision-matched sessions)

## 1. Key Empirical Findings & Confirmed DSP Quirks

1. **Far-Field Z-Axis Scatter:** Empirical $\sigma_z(R) \approx 0.55 + 0.0716 R$ m. Reliable Z-trust cutoff: **`13.3 m`**. Onboard 3D `myDBSCAN` (`dx²+dy²+dz² <= 9`) shatters **`23.1%`** of 2D-close point pairs (`15.5%` on Vision-confirmed same-object pairs).
2. **Standstill Jitter vs. Onboard 0.05 m/s Gate:** Across `34` standstill segments (`7,566` frames), **`69.3%`** of static points exceed onboard's `0.05 m/s` gate! Empirical standstill P95=`1.422` m/s, P99.5=`1.891` m/s. Recommended static Doppler floor: **`0.650 m/s`**.
3. **Antenna Gain Roll-Off & RCS Scaling:** Fitted azimuth roll-off $k_{az} = 15.11$ dB/rad², boresight SNR slope = `-6.0` dB/decade (vs. -40 dB/dec theoretical).
4. **Multipath & Destructive Row Filter:** Onboard `detectAndFilterReflections.py` (2 m Y-row + `|dv| < 0.5`) falsely collides **`651`** distinct Vision-confirmed real-object pairs (`37.0%` of same-row pairs). Calibrated sidelobe gate requires `ΔSNR >= 10.0 dB`.
5. **Ego-Motion Tiering:** Pure-Radar Doppler RANSAC vs. VCU CAN moving error P50=`0.189` m/s, P90=`0.730` m/s. Phone IMU vs. CAN yaw correlation = `0.707` (MAE=`6.09` deg/s).
6. **Onboard TLV 3 Baseline Audit:** Standstill mean stationary tracks/frame = **`0.037`** (vs. `1.305` moving); track churn (`< 10` frames) = **`42.3%`**; Vision Recall: `0-20m=66.42%`, `20-40m=49.42%`, `40-70m=52.41%`; In-FOV Unmatched FP = **`77.67%`**.

## 2. Test 0 Vision-Guided Class × Range Matrix (Large Far vs. Small Near)

| Class | Range Bin | Instances | Pts (P50) | Raw RCS P50 (dB) | SNR P50 (dB) | Extent XY P50 (m) | Z Std P50 (m) |
|---|---|---:|---:|---:|---:|---:|---:|
| `truck_bus` | `0-15m` | 2833 | 12.0 | 63.5 | 23.6 | 4.27 | 0.88 |
| `truck_bus` | `15-30m` | 2121 | 6.0 | 73.1 | 19.6 | 3.58 | 1.37 |
| `truck_bus` | `30-50m` | 1173 | 4.0 | 81.2 | 17.3 | 5.47 | 2.25 |
| `truck_bus` | `50-80m` | 796 | 3.0 | 88.9 | 16.6 | 9.00 | 3.45 |
| `car` | `0-15m` | 2987 | 12.0 | 63.5 | 24.7 | 3.54 | 0.73 |
| `car` | `15-30m` | 3370 | 7.0 | 74.4 | 20.9 | 2.96 | 1.34 |
| `car` | `30-50m` | 2311 | 4.0 | 82.4 | 18.1 | 2.46 | 1.49 |
| `car` | `50-80m` | 2540 | 3.0 | 89.3 | 17.0 | 8.36 | 3.07 |
| `two_wheeler` | `0-15m` | 1297 | 5.0 | 61.6 | 25.4 | 1.44 | 0.28 |
| `two_wheeler` | `15-30m` | 225 | 3.0 | 69.6 | 17.9 | 1.59 | 0.81 |
| `two_wheeler` | `30-50m` | 30 | 2.5 | 79.0 | 17.1 | 3.13 | 2.16 |
| `two_wheeler` | `50-80m` | 10 | 2.0 | 86.0 | 15.5 | 1.78 | 0.91 |
| `person` | `0-15m` | 6432 | 3.0 | 61.3 | 21.6 | 1.37 | 0.37 |
| `person` | `15-30m` | 4197 | 2.0 | 70.8 | 17.7 | 1.37 | 0.59 |
| `person` | `30-50m` | 1347 | 2.0 | 79.8 | 16.7 | 1.66 | 1.26 |
| `person` | `50-80m` | 730 | 3.0 | 88.2 | 17.0 | 4.12 | 2.58 |

## 3. Diagnostic Visualizations

![01_z_trust_and_3d_shatter.png](01_z_trust_and_3d_shatter.png)
![02_standstill_jitter_profile.png](02_standstill_jitter_profile.png)
![03_antenna_rolloff_and_rcs.png](03_antenna_rolloff_and_rcs.png)
![04_vision_class_x_range_matrix.png](04_vision_class_x_range_matrix.png)
![05_multipath_and_row_collision.png](05_multipath_and_row_collision.png)
![06_ego_residuals_and_tlv3_audit.png](06_ego_residuals_and_tlv3_audit.png)
