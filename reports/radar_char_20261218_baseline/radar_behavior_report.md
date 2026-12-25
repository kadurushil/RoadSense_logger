# TI AWR1843BOOST Empirical Radar Point-Cloud Characterization Report

- **Generated (UTC):** `2026-12-24T08:55:57.587677+00:00`
- **Firmware (TLV 7):** DSS `3.6.2`, MSS `1.0.0`, Tracker `1.1.8` (Q=7, step=0.007812 m)
- **Sessions Analyzed:** `1` (`36,022` radar frames total; `1` Vision-matched sessions)

## 1. Key Empirical Findings & Confirmed DSP Quirks

1. **Far-Field Z-Axis Scatter:** Empirical $\sigma_z(R) \approx 0.64 + 0.0671 R$ m. Reliable Z-trust cutoff: **`12.8 m`**. Onboard 3D `myDBSCAN` (`dx²+dy²+dz² <= 9`) shatters **`20.8%`** of 2D-close point pairs (`8.5%` on Vision-confirmed same-object pairs).
2. **Standstill Jitter vs. Onboard 0.05 m/s Gate:** Across `12` standstill segments (`14,020` frames), **`72.3%`** of static points exceed onboard's `0.05 m/s` gate! Empirical standstill P95=`1.891` m/s, P99.5=`1.891` m/s. Recommended static Doppler floor: **`0.650 m/s`**.
3. **Antenna Gain Roll-Off & RCS Scaling:** Fitted azimuth roll-off $k_{az} = 13.27$ dB/rad², boresight SNR slope = `-7.7` dB/decade (vs. -40 dB/dec theoretical).
4. **Multipath & Destructive Row Filter:** Onboard `detectAndFilterReflections.py` (2 m Y-row + `|dv| < 0.5`) falsely collides **`1243`** distinct Vision-confirmed real-object pairs (`35.0%` of same-row pairs). Calibrated sidelobe gate requires `ΔSNR >= 10.0 dB`.
5. **Ego-Motion Tiering:** Pure-Radar Doppler RANSAC vs. VCU CAN moving error P50=`0.205` m/s, P90=`0.470` m/s. Phone IMU vs. CAN yaw correlation = `0.5` (MAE=`4.96` deg/s).
6. **Onboard TLV 3 Baseline Audit:** Standstill mean stationary tracks/frame = **`0.126`** (vs. `1.260` moving); track churn (`< 10` frames) = **`45.3%`**; Vision Recall: `0-20m=56.19%`, `20-40m=32.64%`, `40-70m=21.95%`; In-FOV Unmatched FP = **`74.82%`**.

## 2. Test 0 Vision-Guided Class × Range Matrix (Large Far vs. Small Near)

| Class | Range Bin | Instances | Pts (P50) | Raw RCS P50 (dB) | SNR P50 (dB) | Extent XY P50 (m) | Z Std P50 (m) |
|---|---|---:|---:|---:|---:|---:|---:|
| `truck_bus` | `0-15m` | 7877 | 6.0 | 62.4 | 22.8 | 2.29 | 0.67 |
| `truck_bus` | `15-30m` | 2665 | 4.0 | 71.7 | 19.3 | 2.32 | 0.89 |
| `truck_bus` | `30-50m` | 219 | 4.0 | 80.6 | 18.4 | 3.59 | 1.46 |
| `truck_bus` | `50-80m` | 19 | 1.0 | 87.4 | 15.7 | 3.06 | 5.14 |
| `car` | `0-15m` | 4299 | 9.0 | 62.9 | 24.4 | 2.59 | 0.58 |
| `car` | `15-30m` | 1889 | 3.0 | 71.2 | 18.7 | 1.53 | 0.64 |
| `car` | `30-50m` | 545 | 2.0 | 79.9 | 16.4 | 2.15 | 1.22 |
| `car` | `50-80m` | 183 | 1.0 | 87.2 | 16.4 | 4.15 | 2.89 |
| `two_wheeler` | `0-15m` | 848 | 2.0 | 59.2 | 25.7 | 1.37 | 0.29 |
| `two_wheeler` | `15-30m` | 32 | 2.0 | 66.9 | 17.3 | 0.72 | 0.32 |
| `person` | `0-15m` | 9753 | 3.0 | 58.8 | 24.3 | 1.32 | 0.24 |
| `person` | `15-30m` | 2048 | 2.0 | 69.2 | 17.8 | 0.92 | 0.53 |
| `person` | `30-50m` | 123 | 2.0 | 79.9 | 17.2 | 3.62 | 1.35 |
| `person` | `50-80m` | 22 | 2.0 | 88.5 | 17.3 | 1.17 | 0.85 |

## 3. Diagnostic Visualizations

![01_z_trust_and_3d_shatter.png](01_z_trust_and_3d_shatter.png)
![02_standstill_jitter_profile.png](02_standstill_jitter_profile.png)
![03_antenna_rolloff_and_rcs.png](03_antenna_rolloff_and_rcs.png)
![04_vision_class_x_range_matrix.png](04_vision_class_x_range_matrix.png)
![05_multipath_and_row_collision.png](05_multipath_and_row_collision.png)
![06_ego_residuals_and_tlv3_audit.png](06_ego_residuals_and_tlv3_audit.png)
