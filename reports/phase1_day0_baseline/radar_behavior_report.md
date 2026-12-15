# TI AWR1843BOOST Empirical Radar Point-Cloud Characterization Report

- **Generated (UTC):** `2026-12-14T10:55:39.043572+00:00`
- **Firmware (TLV 7):** DSS `1.0.0`, MSS `1.0.0`, Tracker `1.0.0` (Q=7, step=0.007812 m)
- **Sessions Analyzed:** `34` (`501,583` radar frames total; `9` Vision-matched sessions)

## 1. Key Empirical Findings & Confirmed DSP Quirks

1. **Far-Field Z-Axis Scatter:** Empirical $\sigma_z(R) \approx 0.38 + 0.1150 R$ m. Reliable Z-trust cutoff: **`10.0 m`**. Onboard 3D `myDBSCAN` (`dx²+dy²+dz² <= 9`) shatters **`20.5%`** of 2D-close point pairs (`10.3%` on Vision-confirmed same-object pairs).
2. **Standstill Jitter vs. Onboard 0.05 m/s Gate:** Across `525` standstill segments (`95,145` frames), **`53.4%`** of static points exceed onboard's `0.05 m/s` gate! Empirical standstill P95=`1.422` m/s, P99.5=`1.891` m/s. Recommended static Doppler floor: **`0.650 m/s`**.
3. **Antenna Gain Roll-Off & RCS Scaling:** Fitted azimuth roll-off $k_{az} = 9.10$ dB/rad², boresight SNR slope = `-3.1` dB/decade (vs. -40 dB/dec theoretical).
4. **Multipath & Destructive Row Filter:** Onboard `detectAndFilterReflections.py` (2 m Y-row + `|dv| < 0.5`) falsely collides **`1780`** distinct Vision-confirmed real-object pairs (`33.3%` of same-row pairs). Calibrated sidelobe gate requires `ΔSNR >= 10.0 dB`.
5. **Ego-Motion Tiering:** Pure-Radar Doppler RANSAC vs. VCU CAN moving error P50=`0.221` m/s, P90=`0.543` m/s. Phone IMU vs. CAN yaw correlation = `0.6021` (MAE=`5.98` deg/s).
6. **Onboard TLV 3 Baseline Audit:** Standstill mean stationary tracks/frame = **`0.054`** (vs. `0.928` moving); track churn (`< 10` frames) = **`42.5%`**; Vision Recall: `0-20m=46.85%`, `20-40m=30.17%`, `40-70m=23.57%`; In-FOV Unmatched FP = **`77.55%`**.

## 2. Test 0 Vision-Guided Class × Range Matrix (Large Far vs. Small Near)

| Class | Range Bin | Instances | Pts (P50) | Raw RCS P50 (dB) | SNR P50 (dB) | Extent XY P50 (m) | Z Std P50 (m) |
|---|---|---:|---:|---:|---:|---:|---:|
| `truck_bus` | `0-15m` | 9457 | 4.0 | 61.3 | 22.4 | 3.08 | 0.45 |
| `truck_bus` | `15-30m` | 5936 | 4.0 | 73.4 | 20.8 | 3.41 | 0.38 |
| `truck_bus` | `30-50m` | 1321 | 4.0 | 81.7 | 18.5 | 6.62 | 0.63 |
| `truck_bus` | `50-80m` | 518 | 3.0 | 89.9 | 18.8 | 11.90 | 0.00 |
| `car` | `0-15m` | 13467 | 3.0 | 60.1 | 21.4 | 2.29 | 0.38 |
| `car` | `15-30m` | 7829 | 2.0 | 72.0 | 18.8 | 2.21 | 0.61 |
| `car` | `30-50m` | 4385 | 2.0 | 81.6 | 17.8 | 2.87 | 0.46 |
| `car` | `50-80m` | 1718 | 2.0 | 88.7 | 17.5 | 4.84 | 0.54 |
| `two_wheeler` | `0-15m` | 4866 | 2.0 | 61.4 | 22.7 | 1.47 | 0.22 |
| `two_wheeler` | `15-30m` | 760 | 2.0 | 70.3 | 19.8 | 1.67 | 0.29 |
| `two_wheeler` | `30-50m` | 15 | 2.0 | 85.0 | 24.8 | 2.32 | 0.00 |
| `two_wheeler` | `50-80m` | 9 | 1.0 | 88.8 | 15.2 | 9.90 | 1.22 |
| `person` | `0-15m` | 16704 | 2.0 | 60.8 | 21.1 | 1.37 | 0.24 |
| `person` | `15-30m` | 10707 | 2.0 | 70.7 | 18.4 | 1.36 | 0.32 |
| `person` | `30-50m` | 1356 | 2.0 | 80.4 | 18.0 | 1.40 | 0.38 |
| `person` | `50-80m` | 163 | 1.0 | 88.5 | 17.4 | 3.06 | 0.46 |

## 3. Diagnostic Visualizations

![01_z_trust_and_3d_shatter.png](01_z_trust_and_3d_shatter.png)
![02_standstill_jitter_profile.png](02_standstill_jitter_profile.png)
![03_antenna_rolloff_and_rcs.png](03_antenna_rolloff_and_rcs.png)
![04_vision_class_x_range_matrix.png](04_vision_class_x_range_matrix.png)
![05_multipath_and_row_collision.png](05_multipath_and_row_collision.png)
![06_ego_residuals_and_tlv3_audit.png](06_ego_residuals_and_tlv3_audit.png)
