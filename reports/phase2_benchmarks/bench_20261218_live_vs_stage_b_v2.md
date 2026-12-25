# 4-Way Benchmark: `session_20261218_143022` (Vision vs. Onboard vs. `CUSTOM_LIVE` vs. `CUSTOM_NEW_STAGE_B`)

- **Frames Evaluated:** `36,022` (`CUSTOM_LIVE` aligned: `36,009` frames, ABI `13400`)
- **Comparison MCAP:** `reports/phase2_benchmarks/session_20261218_143022_live_vs_stage_b.mcap`
  - `/radar/custom_tracks_live` = `CUSTOM_LIVE` (Dec 18 phone live tracker before Stage B)
  - `/radar/custom_tracks` = `CUSTOM_NEW_STAGE_B` (New C++17 engine with Stage B `tau_real=0.15` + 4-class dynamic classifier)
  - `/radar/tracks` = `ONBOARD_TLV3` (TI AWR1843 firmware tracker)
  - `/vision/geo_tracks` + `/vision/2d_boxes` = YOLO26 Vision reference

## 1. Side-by-Side Quantitative Scorecard

| Metric | ONBOARD TLV3 | CUSTOM_LIVE (Dec 18) | CUSTOM_STAGE_A (Base) | CUSTOM_NEW_STAGE_B | Delta (NEW vs LIVE) | Delta (NEW vs Stage A) |
|---|---:|---:|---:|---:|---:|---:|
| Overall Vision Recall (%) | `51.92` | `54.79` | `60.34` | **`59.77`** | `+4.98` | `-0.57` |
| IN_PATH (<=1.8m) Vision Recall (%) | `46.21` | `55.80` | `57.03` | **`56.91`** | `+1.11` | `-0.12` |
| Moving Vision Recall (%) | `63.26` | `58.09` | `64.73` | **`64.04`** | `+5.95` | `-0.69` |
| Stationary Vision Recall (%) | `26.18` | `47.31` | `50.40` | **`50.08`** | `+2.77` | `-0.32` |
| Vision Recall 0–20 m (%) | `56.19` | `59.81` | `65.76` | **`65.18`** | `+5.37` | `-0.58` |
| Vision Recall 20–40 m (%) | `32.64` | `32.33` | `36.03` | **`35.48`** | `+3.15` | `-0.55` |
| Vision Recall 40–70 m (%) | `21.95` | `17.95` | `21.64` | **`21.44`** | `+3.49` | `-0.20` |
| In-FOV Dynamic Tracks Evaluated | `50,489` | `35,099` | `52,715` | **`48,049`** | `+12,950` | `-4,666` |
| In-FOV Dynamic Unmatched FP (%) | `71.21` | `65.36` | `70.57` | **`68.22`** | `+2.86` | `-2.35` |
| In-FOV Overall Unmatched FP (%) | `74.82` | `75.27` | `77.85` | **`77.06`** | `+1.79` | `-0.79` |
| Standstill Mean Tracks / Frame | `1.87` | `3.54` | `4.25` | **`4.15`** | `+0.61` | `-0.10` |
| Moving Mean Tracks / Frame | `3.42` | `3.73` | `4.71` | **`4.36`** | `+0.62` | `-0.35` |
| Short Track Churn <10 fr (%) | `45.26` | `53.60` | `57.47` | **`61.54`** | `+7.94` | `+4.07` |
| Median Track Lifespan (frames) | `11.00` | `8.00` | `8.00` | **`7.00`** | `-1.00` | `-1.00` |
| Longitudinal MAE <35m (m) | `1.71` | `1.80` | `1.76` | **`1.75`** | `-0.05` | `-0.00` |
| Lateral MAE <35m (m) | `0.76` | `0.87` | `0.85` | **`0.84`** | `-0.02` | `-0.01` |

## 2. Stage B Radar-Only 4-Class Dynamic Semantic Self-Validation (vs. YOLO26)

- **Matched Dynamic Observations:** `13,468`
- **`VEHICLE` vs. `VRU` Accuracy:** **`85.96%`**
- **Exact 4-Class Accuracy:** **`74.40%`**

| Radar Dynamic Class | Vision Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `CAR` | `1,597` | `45.7%` | `39.1%` | `42.2%` |
| `TRUCK_BUS` | `2,743` | `50.2%` | `47.6%` | `48.9%` |
| `TWO_WHEELER` | `263` | `33.6%` | `74.1%` | `46.2%` |
| `PEDESTRIAN` | `8,865` | `88.5%` | `89.0%` | `88.8%` |

## 3. Track Class Distribution (`CUSTOM_LIVE` vs. `CUSTOM_NEW_STAGE_B`)

- **`CUSTOM_LIVE` (Dec 18):** `{'VRU': 15867, 'STATIC_HAZARD': 63482, 'VEHICLE': 39842, 'POLE': 5846, 'PARKED_VEHICLE': 6870}`
- **`CUSTOM_NEW_STAGE_B`:** `{'STATIC_HAZARD': 62679, 'VRU': 6256, 'CAR': 4901, 'VEHICLE': 28569, 'TRUCK_BUS': 7448, 'TWO_WHEELER': 1446, 'PEDESTRIAN': 28390, 'PARKED_VEHICLE': 7146, 'POLE': 7391}`
