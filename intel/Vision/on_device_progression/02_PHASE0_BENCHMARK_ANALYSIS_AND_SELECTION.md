# Phase 0 Benchmark Analysis & Top 3 Model Selection (`SM-M325F`)

> **Device Under Test:** Samsung Galaxy M32 (`SM-M325F`, MediaTek Helio G80 `2×A75 + 6×A55`, `Mali-G52 MC2`, Android 13)  
> **Raw CSV Archive:** [phase0_m32_results.csv](phase0_m32_results.csv)  
> **Decision Log:** [00_INDEX_AND_DECISION_LOG.md](00_INDEX_AND_DECISION_LOG.md)

---

## 1. Optimization Progression Summary (Before vs. After)

| Optimization Stage | Key Bottleneck Found | Fix Applied | Measured Impact (`SM-M325F`) |
| :--- | :--- | :--- | :--- |
| **Baseline (`12:18`–`12:23`)** | Per-pixel `DirectByteBuffer.put()` (307,200 JNI calls/frame); Compose `benchmarkSnapshot` + `latestVisionResult` waking UI at 5–10 Hz | Pure-Kotlin bulk `ByteArray`/`FloatArray` copy + hoisted rotation tables; `1 Hz` benchmark & `2 Hz` telemetry UI throttling | **`Pre`:** `31.9 ms -> 2.05 ms` (`UINT8`) / `70.1 ms -> 6.6–7.9 ms` (`FLOAT32`)<br>**`UiPerf drawP50`:** `16.2–25.0 ms -> 1.7–2.3 ms`<br>**`UiPerf animP50`:** `11.8–24.2 ms -> 0.00 ms` |
| **Standalone (`14:05`–`14:06`)** | ADB / live screen mirroring contended for Mali-G52 GPU & LPDDR4X memory bandwidth (~20 ms penalty) | Tested untethered on-device at `31.8°C` | **`YOLO26n` Infer:** `67.3 ms -> 46.6–47.9 ms`<br>**`UiPerf p50`:** `10.9–13.1 ms` (60 FPS smooth UI) |

---

## 2. Cross-Model Benchmark Comparison (Post-Optimization, 60s Live Camera, 10 Hz Target)

| Rank | Model & Delegate | Input | Asset Size | `Pre` (ms) | `Infer` (ms) | `Post` (ms) | `Total` Mean / P50 / P95 (ms) | `FPS` | Busy Drops | `ΔT` (60s) | Verdict |
| :-: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **1** | **`YOLO26n INT8` (`GPU v2`)** | `320×320` FP32 | `2.55 MiB` | `7.91` | **`46.59`** | `4.53` | `59.03 / 57.08 / 77.56` | `9.45` | `15` | `0.00°C` | **Top Pick (Best Accuracy × Speed × Size)** |
| **2** | **`YOLO26n FP16` (`GPU v2`)** | `320×320` FP32 | `4.73 MiB` | `7.70` | `47.86` | `4.71` | `60.27 / 57.04 / 83.38` | `9.39` | `28` | `0.00°C` | **Top 2 (Zero-Quant-Loss Alternative)** |
| **3** | **`MobileNetV3-SSD` (`XNNPACK 4T`)** | `320×320` UINT8 | `6.86 MiB` | **`2.05`** | `51.24` | **`0.08`** | **`53.36 / 52.33 / 61.48`** | **`9.54`** | **`0`** | `0.00°C` | **Top 3 (Lowest Jitter / CPU-Only Fallback)** |
| — | `MobileNetV3-SSD` (`GPU v2`) | `320×320` UINT8 | `6.86 MiB` | `5.75` | `49.51` | `0.13` | `55.39 / 53.85 / 73.55` | `9.53` | `0` | `0.00°C` | Redundant (`XNNPACK 4T` is faster & frees GPU) |
| — | `SSD-MobileNetV1 Quant` (`GPU v2`) | `300×300` UINT8 | `3.99 MiB` | `6.32` | `66.66` | `0.13` | `73.11 / 70.34 / 93.14` | `9.37` | `30` | `0.00°C` | Eliminated (slower than MobileNetV3 & YOLO26n) |
| — | `SSD-MobileNetV1 Quant` (`XNNPACK 4T`) | `300×300` UINT8 | `3.99 MiB` | `2.02` | `132.39` | `0.07` | `134.48 / 133.81 / 140.22` | `5.66` | `701` | `0.00°C` | Eliminated |
| — | `EfficientDet-Lite0` (`XNNPACK 4T`) | `320×320` UINT8 | `4.35 MiB` | `2.08`* | `119.12`* | `0.07`* | `125.52 / 121.42 / 151.10`* | `~7.0` | — | — | Eliminated (too slow for 10 Hz) |

*\*`EfficientDet-Lite0` post-optimization figures from `n=51` `VisionTrace` frames in `app_run_20261208_140032/app_system.log`; 60s pre-optimization run was `177.19 ms` (`4.66 FPS`).*

---

## 3. Hardware Ceiling & Architecture Notes (`SM-M325F` & MobileNetV4)

1. **`<= 30 ms` Target vs. `SM-M325F` Hardware Ceiling:**
   * On `SM-M325F` (Helio G80 / `Mali-G52 MC2`), neural execution itself plateaus at **`46.6–51.2 ms`** across the fastest `320×320` COCO detectors (`YOLO26n` and `MobileNetV3-SSD`), because the SoC lacks a dedicated TFLite-accessible NPU delegate for these graphs.
   * However, because RoadSense schedules Vision at **`10 Hz` (`100 ms` period)**, **`53–60 ms` (`P95 = 61–83 ms`)** fits comfortably inside the `100 ms` cadence—achieving **`9.4–9.5 FPS`**, **`0.00°C` 60s thermal rise**, and **no `UiPerf` Skia regressions**.
2. **`YOLO26n INT8` vs `YOLO26n FP16` (`GPU v2`):**
   * Both ran nearly identically on `P50` (`57.08 ms` vs `57.04 ms`), while **`YOLO26n INT8`** achieved tighter **`P95` (`77.56 ms` vs `83.38 ms`)**, fewer busy drops (`15` vs `28`), and **`46%` smaller asset size (`2.55 MiB` vs `4.73 MiB`)**.
3. **Why `MobileNetV4-Conv-S` Is Deferred to Stage-2:**
   * `MobileNetV4-Conv-S` (`~3.8M` params, `0.44 GFLOPs`) is an ImageNet-1K image classification backbone—no drop-in COCO bounding-box `.tflite` weights exist in TensorFlow Model Garden / MediaPipe / Hugging Face without training a custom detection head. It remains a strong future candidate for **Stage-2 crop classification** (traffic signs, road/weather state).

---

## 4. Top 3 Shortlist & Busy-Traffic Evaluation Criteria

1. **`YOLO26n INT8` (`GPU v2`)** — Primary Candidate (best overall accuracy × speed × APK size).
2. **`YOLO26n FP16` (`GPU v2`)** — Zero-quantization-loss A/B comparison candidate.
3. **`MobileNetV3-SSD` (`XNNPACK 4T`)** — CPU-only, zero-busy-drop fallback (leaves `Mali-G52` GPU free for OpenGL BEV rendering in `SBS`).

### What to Check During Busy Traffic Testing (Before Approving Plan 124 / Phase 1)
1. **Two-Wheeler & Mid-Range (`15–40 m`) Recall:** Compare `YOLO26n INT8` vs `YOLO26n FP16` vs `MobileNetV3-SSD` on motorcycles, autos/cars, trucks, and pedestrians at `conf = 0.30`.
2. **5-Minute Thermal Stability (`5m Gate` with `Bypass >43°C` OFF):** Confirm `ΔT < +2.0°C` without hitting `MODERATE` auto-pause.
3. **Phase 1 Default Lock-In:** Confirm which of the Top 3 should become `DEFAULT_VISION_MODEL` + `DEFAULT_VISION_DELEGATE` in [Plan 124](../../Implementations/07_PERCEPTION_AND_VALIDATION/124_plan_phase1_production_vision_detector.md), plus overlay layering (`behind` Radar lollipops) and off-tab recording behavior.
