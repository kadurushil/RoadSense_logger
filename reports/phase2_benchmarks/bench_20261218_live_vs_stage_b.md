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
| Overall Vision Recall (%) | `51.92` | `54.79` | `55.68` | **`55.41`** | `+0.62` | `-0.27` |
| IN_PATH (<=1.8m) Vision Recall (%) | `46.21` | `55.80` | `55.34` | **`55.27`** | `-0.53` | `-0.07` |
| Moving Vision Recall (%) | `63.26` | `58.09` | `58.94` | **`58.61`** | `+0.52` | `-0.33` |
| Stationary Vision Recall (%) | `26.18` | `47.31` | `48.27` | **`48.16`** | `+0.85` | `-0.11` |
| Vision Recall 0–20 m (%) | `56.19` | `59.81` | `60.63` | **`60.34`** | `+0.53` | `-0.29` |
| Vision Recall 20–40 m (%) | `32.64` | `32.33` | `33.39` | **`33.28`** | `+0.95` | `-0.11` |
| Vision Recall 40–70 m (%) | `21.95` | `17.95` | `20.82` | **`20.10`** | `+2.15` | `-0.72` |
| In-FOV Dynamic Tracks Evaluated | `50,489` | `35,099` | `35,340` | **`34,106`** | `-993` | `-1,234` |
| In-FOV Dynamic Unmatched FP (%) | `71.21` | `65.36` | `66.29` | **`65.40`** | `+0.04` | `-0.89` |
| In-FOV Overall Unmatched FP (%) | `74.82` | `75.27` | `76.00` | **`75.77`** | `+0.50` | `-0.23` |
| Standstill Mean Tracks / Frame | `1.87` | `3.54` | `3.78` | **`3.73`** | `+0.19` | `-0.05` |
| Moving Mean Tracks / Frame | `3.42` | `3.73` | `3.75` | **`3.66`** | `-0.07` | `-0.08` |
| Short Track Churn <10 fr (%) | `45.26` | `53.60` | `56.82` | **`58.02`** | `+4.42` | `+1.20` |
| Median Track Lifespan (frames) | `11.00` | `8.00` | `8.00` | **`7.00`** | `-1.00` | `-1.00` |
| Longitudinal MAE <35m (m) | `1.71` | `1.80` | `1.80` | **`1.80`** | `+0.01` | `+0.00` |
| Lateral MAE <35m (m) | `0.76` | `0.87` | `0.87` | **`0.87`** | `+0.00` | `+0.00` |

## 2. Stage B Radar-Only 4-Class Dynamic Semantic Self-Validation (vs. YOLO26)

- **Matched Dynamic Observations:** `8,949`
- **`VEHICLE` vs. `VRU` Accuracy:** **`88.71%`**
- **Exact 4-Class Accuracy:** **`71.90%`**

| Radar Dynamic Class | Vision Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `CAR` | `1,748` | `56.4%` | `56.4%` | `56.4%` |
| `TRUCK_BUS` | `2,026` | `55.0%` | `46.4%` | `50.4%` |
| `TWO_WHEELER` | `280` | `31.3%` | `84.6%` | `45.7%` |
| `PEDESTRIAN` | `4,895` | `90.2%` | `87.3%` | `88.7%` |

## 3. Track Class Distribution (`CUSTOM_LIVE` vs. `CUSTOM_NEW_STAGE_B`)

- **`CUSTOM_LIVE` (Dec 18):** `{'VRU': 15867, 'STATIC_HAZARD': 63482, 'VEHICLE': 39842, 'POLE': 5846, 'PARKED_VEHICLE': 6870}`
- **`CUSTOM_NEW_STAGE_B`:** `{'STATIC_HAZARD': 63758, 'VRU': 4535, 'CAR': 5189, 'VEHICLE': 18206, 'TWO_WHEELER': 1542, 'TRUCK_BUS': 5411, 'PEDESTRIAN': 18333, 'PARKED_VEHICLE': 8327, 'POLE': 7590}`
