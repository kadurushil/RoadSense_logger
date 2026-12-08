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

## 4. Automated 5-Minute MP4 Replay Gate Results (`bench_road.mp4`, `conf = 0.40`)

> **Test Stimulus:** 523s real driving MP4 from `session_20261116_143131` (`1280×720 @ 30 FPS`, `rot = 180°`) replayed offline inside `VisionVideoReplaySource` (`app_run_20261208_143621`, `300s` per model with `30s` cooldown).

| Step | Model & Delegate | Frames | `Mean / P50 / P95` (ms) | `FPS` | Busy Drops | `Avg Dets` | `ΔT` (`300s`) | Python Parity Check |
| :-: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **1/3** | `YOLO26n INT8` (`GPU v2`) | `2261` | `60.58 / 58.75 / 73.37` | `7.53` | `28` | **`0.00`** | `+0.10°C` | **Failed Accuracy Gate:** Python CPU scores `0.65–0.84`; `Mali-G52` OpenCL Dynamic-Range INT8 + FP16 collapses below `0.40` |
| **2/3** | `YOLO26n FP16` (`GPU v2`) | `2265` | `59.46 / 58.51 / 69.34` | `7.55` | `6` | **`0.02`** | `0.00°C` | **Severe Recall Drop:** Detects only ~`2%` of frames (e.g., `person:0.83`, `car:0.56`); misses `cb=150` `truck:0.79` under `GPU v2` FP16 kernels |
| **3/3** | **`MobileNetV3-SSD` (`XNNPACK 4T`)** | `2263` | **`52.58 / 52.06 / 55.07`** | `7.54` | `8` | **`3.48`** | **`+0.10°C`** | **Matches Python 1-to-1:** `~88%+` frames with road detections (`car`, `truck`, `bus`, `person`); leaves GPU idle for SBS BEV |

### Key Diagnostic Findings from MP4 Replay Gate
1. **Preprocessor & MP4 Pipeline Verified Clean:** `MobileNetV3-SSD` (`XNNPACK 4T`) detected `3.48` objects/frame across `2,263` frames on `bench_road.mp4`, matching Python TFLite frame-for-frame at `cb=9, 48, 60, 148, 487, 1084, 2007`. This rules out any MP4 decoding, `rot=180`, YUV stride, or letterbox error.
2. **Root Cause of Zero/Sparse Detections in Steps 1–2 (`Mali-G52 GPU v2` + `YOLO26n`):**
   * `yolo26n_int8.tflite` (Dynamic-Range INT8 weights, FP32 I/O) + `GpuDelegate` (`CompatibilityList.bestOptionsForThisDevice` with FP16 precision loss allowed + `setQuantizedModelsAllowed(true)`) loses ~`0.25–0.45` confidence on `Mali-G52` OpenCL (`person:0.45–0.54` vs `0.68–0.88` on CPU `XNNPACK 4T` in live tests), yielding **`0.00`** detections at `conf >= 0.40` on driving scenes.
   * Even `yolo26n_fp16.tflite` suffers severe precision degradation on `YOLO26n`'s attention/detection ops (`BATCH_MATMUL`, `SOFTMAX`, `STRIDED_SLICE`) inside `Mali-G52` OpenCL FP16 kernels, dropping recall from Python's strong road detections down to `0.02` dets/frame.
   * **`MobileNetV3-SSD INT8` (`XNNPACK 4T`)** passed the 5-minute thermal gate effortlessly (`+0.10°C`, `0` throttle/pause events) with `52.58 ms` mean (`55.07 ms` P95 — tighter jitter than GPU) and `3.48` detections/frame.

---

## 5. GPU Delegate Fix (`Plan 125`): `YOLO26n` Attention Bug vs. `YOLOv8n-FP16` (`GPU v2`)

Following the MP4 failure above, Stage 1 (`app_run_20261208_151304`) and Stage 2 (`app_run_20261208_152100`, two clean `30s` `bench_road.mp4` sweeps) isolated and resolved the GPU Delegate failure on `Mali-G52 MC2`:

| Model & Delegate | `GPU` Config | `Mean / P50 / P95` (ms) | `FPS` | Busy Drops | `Avg Dets` | `ΔT` (`30s`) | Outcome |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `YOLO26n FP16` (`XNNPACK 4T`, CPU ref) | CPU 4T | `~125–128` | `6.0` | — | **`0.64`** | `0.00°C` | Detects `truck:0.73`, `person:0.83`; too slow (`>120 ms`) for `10 Hz` |
| `YOLO26n FP16` (`GPU FP32`) | `OpenCL`, `precisionLoss=false` | `98.83 / 96.03 / 112.21` | `5.83` | `129` | **`0.00`** | `0.00°C` | Proved FP16 rounding wasn't the culprit — Mali-G52 OpenCL fails on `YOLO26n` attention/transpose ops |
| `YOLO26n FP16` (`GPU GL`) | `OpenGL ES` | Failed -> `XNNPACK 4T` (`128.08`) | `5.36` | `188` | `0.64` | `0.00°C` | Threw `No shader implementation for transpose` cleanly and fell back |
| **`YOLOv8n FP16` (`GPU v2`)** | `OpenCL FP16` + Shader Cache | **`63.38–65.39 / 61.89–63.49 / 75.31–76.53`** | **`6.78–6.95`** | **`1`** (Run 2) | **`0.44–0.45`** | **`0.00–0.10°C`** | **FIXED GPU EXECUTION:** Zero `BATCH_MATMUL`; detects `truck:0.78`, `person:0.86`; `188 ms` warm load |
| `YOLOv8n FP16` (`GPU FP32`) | `OpenCL`, `precisionLoss=false` | `115.12–121.18 / 116.67–120.62 / 126.36` | `5.06–5.32` | `191–230` | `0.38–0.43` | `0.00°C` | Same recall as FP16 GPU (`0.43` vs `0.44`), ~2× slower |
| **`MobileNetV3-SSD` (`XNNPACK 4T`)** | CPU 4T | **`52.31–52.40 / 52.14–52.25 / 55.11–55.14`** | **`6.90–6.93`** | **`0–4`** | **`4.59–4.60`** | **`0.00°C`** | Tightest latency/jitter, highest vehicle count (`car`, `truck`, `bus`, `person`), leaves GPU free |

### Key Conclusions
1. **Why `YOLO26n` Broke on `GPU v2`:** `YOLO26n` exports two multi-head self-attention blocks (`TRANSPOSE -> RESHAPE -> BATCH_MATMUL -> SOFTMAX -> BATCH_MATMUL`) that ARM `Mali-G52` OpenCL mis-computes (even with `precisionLossAllowed = false`) and `OpenGL ES` rejects (`No shader implementation for transpose`).
2. **Why `YOLOv8n-FP16` Fixed `GPU v2`:** Attention-free `YOLOv8n` (`0` `BATCH_MATMUL` ops) executes reliably on `Mali-G52` OpenCL in `FP16` at **`63.4–65.4 ms` (`48–56 ms` inference)** with `188 ms` cached warm loads (`setSerializationParams`) and **`0.44–0.45` detections/frame** (`truck:0.78`, `person:0.86`) matching `GPU FP32` (`0.43`).
3. **Final Shortlist Ready for 5m Gate / Phase 1 Lock-In:**
   * **`MobileNetV3-SSD` (`XNNPACK 4T`):** Fastest (`52.4 ms`, `P95 = 55.1 ms`), `+0.10°C` 5m thermal, highest `dets` (`3.48–4.60`), leaves GPU free for `SBS` OpenGL.
   * **`YOLOv8n FP16` (`GPU v2`):** Best GPU-accelerated YOLO (`63.4–65.4 ms`, `P95 = 75.3 ms`), strong `truck`/`person` confidence (`0.78–0.86`), needs only a 5m gate confirmation if preferred over `MobileNetV3-SSD`.

### What to Decide Before Approving Plan 124 / Phase 1
1. **Confirm Phase 1 Default:** Choose between **`MobileNetV3-SSD (XNNPACK 4T)`** (fastest, GPU-free, already 5m-verified) vs. **`YOLOv8n FP16 (GPU v2)`** (modern Ultralytics CNN after optional 5m MP4 thermal check).
2. **UI & Recording Preferences:** Confirm overlay layering (`behind` Radar lollipops) and off-tab recording behavior in [Plan 124](../../Implementations/07_PERCEPTION_AND_VALIDATION/124_plan_phase1_production_vision_detector.md).
