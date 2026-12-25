# Stage B Phase 1 — Feature Importance & Cross-DSP Drift Audit

- **Candidate Features Evaluated:** `45` | **Locked Production Features:** `24`
- **Binary Evaluation Pool (TRAIN+VAL):** `192,389` rows (`REAL=57,071`, `NOISE=135,318`)
- **4-Class Semantic Pool (TRAIN+VAL):** `57,071` rows

## 1. Locked Production Features (Ranked)

| Rank | Feature | Noise AUC (All) | Noise AUC (D*) | Noise AUC (S*) | 4-Cls MI | LGB Noise Gain | LGB 4-Cls Gain | Cross-DSP KS Drift |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | `num_points_max` | `0.829` | `0.889` | `0.656` | `0.199` | `36.5%` | `7.6%` | `0.157` |
| 2 | `num_points_range_norm` | `0.814` | `0.864` | `0.636` | `0.188` | `19.6%` | `6.1%` | `0.148` |
| 3 | `world_speed_mps` | `0.700` | `0.528` | `0.500` | `0.193` | `5.5%` | `18.5%` | `0.148` |
| 4 | `major_size_m` | `0.724` | `0.737` | `0.557` | `0.322` | `0.7%` | `8.5%` | `0.142` |
| 5 | `area_m2` | `0.721` | `0.681` | `0.595` | `0.348` | `0.1%` | `6.9%` | `0.146` |
| 6 | `point_density` | `0.722` | `0.830` | `0.577` | `0.118` | `0.5%` | `6.6%` | `0.137` |
| 7 | `world_displacement_m` | `0.752` | `0.772` | `0.540` | `0.121` | `0.4%` | `3.3%` | `0.052` |
| 8 | `num_points_std` | `0.783` | `0.833` | `0.614` | `0.056` | `2.3%` | `0.5%` | `0.126` |
| 9 | `minor_size_m` | `0.692` | `0.580` | `0.593` | `0.301` | `0.5%` | `0.6%` | `0.151` |
| 10 | `existence_prob` | `0.763` | `0.745` | `0.539` | `0.024` | `2.6%` | `0.5%` | `0.137` |
| 11 | `excess_snr_max_db` | `0.716` | `0.780` | `0.598` | `0.119` | `0.9%` | `0.1%` | `0.081` |
| 12 | `aspect_ratio` | `0.628` | `0.721` | `0.523` | `0.188` | `2.0%` | `0.5%` | `0.042` |
| 13 | `world_speed_std_mps` | `0.646` | `0.685` | `0.500` | `0.020` | `4.6%` | `0.2%` | `0.145` |
| 14 | `range_m` | `0.540` | `0.595` | `0.555` | `0.094` | `4.5%` | `3.2%` | `0.064` |
| 15 | `snr_spatial_std_db` | `0.749` | `0.784` | `0.593` | `0.048` | `0.0%` | `0.0%` | `0.138` |
| 16 | `straightness_ratio` | `0.520` | `0.589` | `0.555` | `0.141` | `1.7%` | `5.8%` | `0.096` |
| 17 | `radial_vel_spread_mps` | `0.704` | `0.727` | `0.587` | `0.087` | `0.0%` | `0.4%` | `0.129` |
| 18 | `hit_rate` | `0.518` | `0.757` | `0.501` | `0.106` | `0.4%` | `7.8%` | `0.044` |
| 19 | `doppler_geom_err_mps` | `0.595` | `0.624` | `0.512` | `0.084` | `0.3%` | `4.6%` | `0.105` |
| 20 | `dogma_occ_under` | `0.681` | `0.546` | `0.621` | `0.027` | `0.3%` | `1.5%` | `0.136` |
| 21 | `rcs_proxy_p90_db` | `0.641` | `0.722` | `0.507` | `0.073` | `0.1%` | `1.4%` | `0.038` |
| 22 | `excess_snr_mean_db` | `0.635` | `0.708` | `0.575` | `0.102` | `0.7%` | `0.1%` | `0.074` |
| 23 | `abs_azimuth_deg` | `0.580` | `0.611` | `0.528` | `0.080` | `0.3%` | `1.5%` | `0.089` |
| 24 | `is_stationary_flag` | `0.693` | `0.500` | `0.500` | `0.005` | `0.0%` | `0.0%` | `0.148` |

## 2. Pruned Redundant (Collinear `|r| > 0.92`) Features

- Dropped `num_points_mean` (correlated `|r| = 0.948` with higher-ranked `num_points_range_norm`)
- Dropped `age_frames` (correlated `|r| = 0.949` with higher-ranked `world_displacement_m`)
- Dropped `hits` (correlated `|r| = 0.949` with higher-ranked `world_displacement_m`)
