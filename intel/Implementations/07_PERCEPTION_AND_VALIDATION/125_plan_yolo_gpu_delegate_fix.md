# Implementation Plan 125: Fix `YOLO26n` on `GPU v2` (`Mali-G52 MC2`)

> **Date:** 2026-12-08  
> **Target Device:** Samsung Galaxy M32 (`SM-M325F`, Helio G80 / `Mali-G52 MC2`, LiteRT `1.4.1`)  
> **Parent Spec:** [122_spec_on_device_vision_ipm_sensor_fusion.md](122_spec_on_device_vision_ipm_sensor_fusion.md)  
> **Triggering Finding:** Automated `bench_road.mp4` replay (`1280×720@180`, `conf = 0.40`) confirmed **`YOLO26n FP16 (XNNPACK 4T)`** accurately detects `truck:0.73` (`cb=401–450`) and `person:0.83` (`cb=460–499`, `dets=3`) at `~122–126 ms` inference (`6 FPS`), whereas **`YOLO26n FP16 (GPU v2)`** collapsed to `dets=0.02` (`48–59 ms`) and **`YOLO26n INT8 (GPU v2)`** collapsed to `dets=0.00` across `2,261` frames.

---

## 1. Confirmed Root Causes (`TfliteVisionDetector` + Model Graph vs. `Mali-G52 OpenCL`)

1. **OpenCL FP16 Precision Loss on Attention / Decoding Ops (`GpuDelegateFactory.Options`):**
   * `TfliteVisionDetector.kt` calls `CompatibilityList().bestOptionsForThisDevice`, which defaults `isPrecisionLossAllowed = true` (executing shaders in 16-bit `FP16`).
   * `yolo26n_fp16.tflite` (`607` total ops, `604/604` delegated to GPU) contains two self-attention subgraphs (`TRANSPOSE -> RESHAPE -> BATCH_MATMUL -> SOFTMAX -> BATCH_MATMUL -> RESHAPE -> TRANSPOSE`, ops `341–353` and `523–535`) plus `SUB` / `LOGISTIC` box-decoding ops.
   * Under Mali-G52 OpenCL `FP16` (`GpuBackend.OPENCL`), intermediate precision loss in `BATCH_MATMUL`/`SOFTMAX`/anchor decoding destroys mid-field & vehicle confidence (`cb=150` `truck:0.79 -> <0.40`), sparing only occasional large close-up pedestrians (`cb=7748` `person:0.83`).
2. **Dynamic-Range INT8 Weights (`Optimize.DEFAULT` Without Calibration) Forced onto GPU:**
   * `tools/vision/prepare_android_models.py` converts `yolo26n_int8.tflite` using `tf.lite.Optimize.DEFAULT` *without* a calibrated `representative_dataset` (94 `int8` weight tensors, 515 `float32` activation tensors). Passing `setQuantizedModelsAllowed(true)` delegates those hybrid dynamic-range dequant ops onto Mali-G52 OpenCL, dropping scores by `0.20–0.45` (`0.00` dets over `2,261` road frames).
3. **Shader Recompilation Penalty (~2.3 s per Load):**
   * `GpuDelegate` serialization caching (`setSerializationParams(dir, token)`) is not yet configured, causing every model load/benchmark switch to recompile OpenCL kernels from scratch (`2.3 s`).

---

## 2. Staged Engineering Plan

### Stage 1: Isolate GPU Precision & Backend Options in Android (`Zero Model Changes`)
**Goal:** Measure whether forcing FP32 math or switching to the OpenGL ES GPU backend fixes `YOLO26n-FP16` recall on `Mali-G52` and at what latency cost.

1. **Add Configurable GPU Sub-Modes (`VisionModels.kt` & `TfliteVisionDetector.kt`):**
   * Expand `VisionDelegateMode` to benchmark GPU options cleanly alongside `XNNPACK 4T` and baseline `GPU v2`:
     * `GPU_V2_FP16` (current baseline: `OpenCL`, `precisionLossAllowed = true`)
     * `GPU_V2_FP32` (`OpenCL`, `setPrecisionLossAllowed(false)` — **exact FP32 GPU execution**)
     * `GPU_V2_OPENGL` (`setForceBackend(GpuBackend.OPENGL)`, `setPrecisionLossAllowed(false)` — tests ARM Mali GLES compute shader path instead of OpenCL)
   * Enable `setSerializationParams(cacheDir, "${modelSpec.id}_${mode.id}")` under `context.codeCacheDir` so GPU shader compilation happens once.
   * Set `setInferencePreference(GpuDelegateFactory.Options.INFERENCE_PREFERENCE_SUSTAINED_SPEED)` to prevent burst thermal clocks distorting 5m thermal tests.
2. **Fast 30s MP4 Accuracy + Latency Gate (`bench_road.mp4`, `0..30s`):**
   * First `30s` (`cb=0..900`) contains dense trucks, buses, cars, and pedestrians (`cb=150 truck`, `cb=401–499 truck + person`).
   * Verify on `SM-M325F` via ADB:
     * Does **`GPU_V2_FP32`** recover `dets >= 0.70` at `cb=401–499`, and what are `mean_total_ms` / `P95` / `FPS`?
     * Does **`GPU_V2_OPENGL`** outperform `OPENCL` in accuracy or latency?
   * **Decision Gate 1:**
     * If `GPU_V2_FP32` (or `OPENGL`) achieves `mean <= 65 ms` (`~9–10 FPS` at `10 Hz` cadence) **AND** matches `XNNPACK 4T` detections cleanly -> **Done** (promote that GPU option + shader cache).
     * If Mali-G52 FP32 is too slow (`> 80 ms`) OR `BATCH_MATMUL`/`SOFTMAX` still misbehaves on Mali GPU -> proceed to Stage 2.

### Stage 2: Export GPU-Friendly YOLO Models (`tools/vision/prepare_android_models.py`)
**Goal:** Eliminate `Dynamic-Range INT8` and/or attention ops (`BATCH_MATMUL` / `SOFTMAX`) that break Mali GPU shaders, while preserving 320×320 speed.

1. **Calibrated Full-Integer `YOLO26n` (`yolo26n_full_int8.tflite`):**
   * Generate a `64–128` image representative calibration dataset directly from real RoadSense driving footage (`camera_video.mp4` frames across campus/city traffic) instead of `16` Ultralytics stock images.
   * Export full integer-quantized TFLite (`FLOAT32` or `UINT8/INT8` I/O, calibrated activations) via `onnx2tf` / TFLite `representative_dataset` and verify zero score regression in Python first (`cb=150`, `cb=487`, `cb=2008`, `cb=3827`).
2. **Conv-Only YOLO Candidate Without Attention Ops (`YOLOv8n` Baseline Check):**
   * Export `yolov8n.pt` (`320×320`, pure `CONV_2D`/`C2f`/`RESIZE` — **zero `BATCH_MATMUL` or `SOFTMAX` layers**) to `FP16` and `Full-INT8` TFLite under `tools/vision/`.
   * Test `YOLOv8n` on `Mali-G52 GPU v2` (both `FP16` and `FP32` GPU) to confirm whether the attention `BATCH_MATMUL + SOFTMAX` pattern in `YOLO26n` was specifically triggering the Mali-G52 OpenCL numerical failure.

### Stage 3: Verification, Thermal 5m Gate & Phase 1 Lock-In
1. **Unit & Parity Tests:**
   * Add `TfliteVisionDetector` delegate options & shader cache path tests in JVM unit tests (`./gradlew testDebugUnitTest`).
   * Verify Python vs. Android parity on `cb=150`, `cb=460–499`, `cb=2008`, `cb=3827` of `bench_road.mp4`.
2. **5-Minute Thermal & Accuracy Gate (`Suite 3×5m`):**
   * Run `300s` automated `bench_road.mp4` gate comparing the winning GPU YOLO config against `MobileNetV3-SSD (XNNPACK 4T)` (`52.6 ms`, `3.48 dets/frame`, `+0.10°C`).
   * Update [02_PHASE0_BENCHMARK_ANALYSIS_AND_SELECTION.md](../../Vision/on_device_progression/02_PHASE0_BENCHMARK_ANALYSIS_AND_SELECTION.md) and lock the Phase 1 production default in [124_plan_phase1_production_vision_detector.md](124_plan_phase1_production_vision_detector.md).

---

## 3. Files Planned to Touch (After User Approval)
* `app/src/main/java/com/bajajauto/roadsense/vision/VisionModels.kt` — add explicit GPU precision/backend delegate modes (`GPU_V2_FP32`, `GPU_V2_OPENGL`, keep `GPU_DELEGATE_V2`).
* `app/src/main/java/com/bajajauto/roadsense/vision/detector/TfliteVisionDetector.kt` — configure `setPrecisionLossAllowed(false)`, `setForceBackend(...)`, `INFERENCE_PREFERENCE_SUSTAINED_SPEED`, and `setSerializationParams(...)`; log exact active GPU backend & precision in `MODEL_LOAD`.
* `app/src/main/java/com/bajajauto/roadsense/vision/VisionPipelineController.kt` — update quick test / suite steps so the 30s & 5m MP4 benchmarks cover the fixed GPU configs cleanly.
* `tools/vision/prepare_android_models.py` (only if Stage 2 export is required) — calibrated driving representative dataset + optional `yolov8n` GPU control export.
* `intel/Vision/on_device_progression/02_PHASE0_BENCHMARK_ANALYSIS_AND_SELECTION.md` — document GPU fix results.
