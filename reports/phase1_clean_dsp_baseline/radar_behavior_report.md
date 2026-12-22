# TI AWR1843BOOST Empirical Radar Point-Cloud Characterization Report

- **Generated (UTC):** `2026-12-22T11:19:35.501689+00:00`
- **Firmware (TLV 7):** DSS `1.0.0`, MSS `1.0.0`, Tracker `1.0.0` (Q=7, step=0.007812 m)
- **Sessions Analyzed:** `27` (`586,539` radar frames total; `12` Vision-matched sessions)

## 1. Key Empirical Findings & Confirmed DSP Quirks

1. **Far-Field Z-Axis Scatter:** Empirical $\sigma_z(R) \approx 0.35 + 0.1254 R$ m. Reliable Z-trust cutoff: **`10.0 m`**. Onboard 3D `myDBSCAN` (`dx²+dy²+dz² <= 9`) shatters **`20.0%`** of 2D-close point pairs (`11.4%` on Vision-confirmed same-object pairs).
2. **Standstill Jitter vs. Onboard 0.05 m/s Gate:** Across `578` standstill segments (`123,115` frames), **`59.8%`** of static points exceed onboard's `0.05 m/s` gate! Empirical standstill P95=`1.422` m/s, P99.5=`1.891` m/s. Recommended static Doppler floor: **`0.650 m/s`**.
3. **Antenna Gain Roll-Off & RCS Scaling:** Fitted azimuth roll-off $k_{az} = 11.97$ dB/rad², boresight SNR slope = `-4.3` dB/decade (vs. -40 dB/dec theoretical).
4. **Multipath & Destructive Row Filter:** Onboard `detectAndFilterReflections.py` (2 m Y-row + `|dv| < 0.5`) falsely collides **`3961`** distinct Vision-confirmed real-object pairs (`34.9%` of same-row pairs). Calibrated sidelobe gate requires `ΔSNR >= 10.0 dB`.
5. **Ego-Motion Tiering:** Pure-Radar Doppler RANSAC vs. VCU CAN moving error P50=`0.223` m/s, P90=`0.566` m/s. Phone IMU vs. CAN yaw correlation = `0.616` (MAE=`5.59` deg/s).
6. **Onboard TLV 3 Baseline Audit:** Standstill mean stationary tracks/frame = **`0.057`** (vs. `1.043` moving); track churn (`< 10` frames) = **`42.7%`**; Vision Recall: `0-20m=55.94%`, `20-40m=37.5%`, `40-70m=41.95%`; In-FOV Unmatched FP = **`77.65%`**.

## 2. Test 0 Vision-Guided Class × Range Matrix (Large Far vs. Small Near)

| Class | Range Bin | Instances | Pts (P50) | Raw RCS P50 (dB) | SNR P50 (dB) | Extent XY P50 (m) | Z Std P50 (m) |
|---|---|---:|---:|---:|---:|---:|---:|
| `truck_bus` | `0-15m` | 21670 | 6.0 | 62.3 | 22.9 | 3.06 | 0.64 |
| `truck_bus` | `15-30m` | 11546 | 4.0 | 73.0 | 20.2 | 3.14 | 0.79 |
| `truck_bus` | `30-50m` | 2829 | 4.0 | 81.4 | 17.9 | 5.77 | 1.55 |
| `truck_bus` | `50-80m` | 1341 | 3.0 | 89.2 | 17.2 | 11.41 | 2.04 |
| `car` | `0-15m` | 22239 | 5.0 | 61.5 | 22.6 | 2.73 | 0.52 |
| `car` | `15-30m` | 14095 | 3.0 | 72.4 | 19.1 | 2.25 | 0.81 |
| `car` | `30-50m` | 7611 | 2.0 | 81.6 | 17.7 | 2.73 | 0.91 |
| `car` | `50-80m` | 4544 | 3.0 | 89.0 | 17.1 | 6.35 | 2.31 |
| `two_wheeler` | `0-15m` | 7702 | 3.0 | 61.4 | 23.5 | 1.45 | 0.27 |
| `two_wheeler` | `15-30m` | 1176 | 3.0 | 70.0 | 19.3 | 1.59 | 0.42 |
| `two_wheeler` | `30-50m` | 45 | 2.0 | 81.2 | 18.4 | 2.43 | 1.38 |
| `two_wheeler` | `50-80m` | 19 | 1.0 | 88.3 | 15.2 | 2.48 | 0.91 |
| `person` | `0-15m` | 35454 | 2.0 | 60.5 | 22.0 | 1.37 | 0.28 |
| `person` | `15-30m` | 17759 | 2.0 | 70.5 | 18.1 | 1.35 | 0.42 |
| `person` | `30-50m` | 2869 | 2.0 | 80.1 | 17.2 | 1.45 | 0.80 |
| `person` | `50-80m` | 923 | 3.0 | 88.3 | 17.0 | 3.82 | 2.25 |

## 3. Diagnostic Visualizations

![01_z_trust_and_3d_shatter.png](01_z_trust_and_3d_shatter.png)
![02_standstill_jitter_profile.png](02_standstill_jitter_profile.png)
![03_antenna_rolloff_and_rcs.png](03_antenna_rolloff_and_rcs.png)
![04_vision_class_x_range_matrix.png](04_vision_class_x_range_matrix.png)
![05_multipath_and_row_collision.png](05_multipath_and_row_collision.png)
![06_ego_residuals_and_tlv3_audit.png](06_ego_residuals_and_tlv3_audit.png)
