# TI AWR1843BOOST Empirical Radar Point-Cloud Characterization Report

- **Generated (UTC):** `2026-12-24T08:55:08.486681+00:00`
- **Firmware (TLV 7):** DSS `3.6.2`, MSS `1.1.0`, Tracker `1.1.9` (Q=7, step=0.007812 m)
- **Sessions Analyzed:** `1` (`28,239` radar frames total; `1` Vision-matched sessions)

## 1. Key Empirical Findings & Confirmed DSP Quirks

1. **Far-Field Z-Axis Scatter:** Empirical $\sigma_z(R) \approx 0.50 + 0.0580 R$ m. Reliable Z-trust cutoff: **`17.3 m`**. Onboard 3D `myDBSCAN` (`dx²+dy²+dz² <= 9`) shatters **`19.6%`** of 2D-close point pairs (`7.0%` on Vision-confirmed same-object pairs).
2. **Standstill Jitter vs. Onboard 0.05 m/s Gate:** Across `22` standstill segments (`3,015` frames), **`72.7%`** of static points exceed onboard's `0.05 m/s` gate! Empirical standstill P95=`1.422` m/s, P99.5=`1.891` m/s. Recommended static Doppler floor: **`0.650 m/s`**.
3. **Antenna Gain Roll-Off & RCS Scaling:** Fitted azimuth roll-off $k_{az} = 18.25$ dB/rad², boresight SNR slope = `-4.4` dB/decade (vs. -40 dB/dec theoretical).
4. **Multipath & Destructive Row Filter:** Onboard `detectAndFilterReflections.py` (2 m Y-row + `|dv| < 0.5`) falsely collides **`217`** distinct Vision-confirmed real-object pairs (`40.0%` of same-row pairs). Calibrated sidelobe gate requires `ΔSNR >= 10.0 dB`.
5. **Ego-Motion Tiering:** Pure-Radar Doppler RANSAC vs. VCU CAN moving error P50=`0.256` m/s, P90=`0.503` m/s. Phone IMU vs. CAN yaw correlation = `0.4359` (MAE=`9.28` deg/s).
6. **Onboard TLV 3 Baseline Audit:** Standstill mean stationary tracks/frame = **`0.027`** (vs. `0.987` moving); track churn (`< 10` frames) = **`49.3%`**; Vision Recall: `0-20m=50.1%`, `20-40m=29.59%`, `40-70m=16.81%`; In-FOV Unmatched FP = **`83.5%`**.

## 2. Test 0 Vision-Guided Class × Range Matrix (Large Far vs. Small Near)

| Class | Range Bin | Instances | Pts (P50) | Raw RCS P50 (dB) | SNR P50 (dB) | Extent XY P50 (m) | Z Std P50 (m) |
|---|---|---:|---:|---:|---:|---:|---:|
| `truck_bus` | `0-15m` | 2233 | 6.0 | 62.0 | 23.9 | 2.79 | 0.40 |
| `truck_bus` | `15-30m` | 1317 | 4.0 | 72.4 | 19.3 | 2.09 | 0.71 |
| `truck_bus` | `30-50m` | 263 | 3.0 | 80.3 | 18.2 | 2.23 | 1.18 |
| `truck_bus` | `50-80m` | 36 | 5.0 | 91.2 | 18.6 | 6.18 | 2.87 |
| `car` | `0-15m` | 925 | 6.0 | 62.9 | 21.9 | 2.28 | 0.44 |
| `car` | `15-30m` | 1203 | 3.0 | 71.0 | 18.2 | 1.54 | 0.51 |
| `car` | `30-50m` | 319 | 2.0 | 79.5 | 16.9 | 2.55 | 1.27 |
| `car` | `50-80m` | 68 | 2.0 | 86.5 | 16.1 | 1.41 | 0.81 |
| `two_wheeler` | `0-15m` | 482 | 4.0 | 62.5 | 23.2 | 1.36 | 0.26 |
| `two_wheeler` | `15-30m` | 65 | 2.0 | 68.3 | 19.7 | 1.39 | 0.36 |
| `person` | `0-15m` | 1665 | 3.0 | 61.5 | 21.4 | 1.36 | 0.29 |
| `person` | `15-30m` | 808 | 2.0 | 69.7 | 17.8 | 0.99 | 0.43 |
| `person` | `30-50m` | 67 | 1.0 | 78.9 | 17.0 | 1.43 | 0.80 |
| `person` | `50-80m` | 11 | 1.0 | 84.9 | 15.5 | 6.88 | 1.17 |

## 3. Diagnostic Visualizations

![01_z_trust_and_3d_shatter.png](01_z_trust_and_3d_shatter.png)
![02_standstill_jitter_profile.png](02_standstill_jitter_profile.png)
![03_antenna_rolloff_and_rcs.png](03_antenna_rolloff_and_rcs.png)
![04_vision_class_x_range_matrix.png](04_vision_class_x_range_matrix.png)
![05_multipath_and_row_collision.png](05_multipath_and_row_collision.png)
![06_ego_residuals_and_tlv3_audit.png](06_ego_residuals_and_tlv3_audit.png)
