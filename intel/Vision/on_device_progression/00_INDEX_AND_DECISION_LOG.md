# On-Device Vision Branch — Master Progression & Decision Log

> **Branch:** `Vision`  
> **Target Device:** Samsung Galaxy M32 (`SM-M325F`, `Mali-G52 MC2`, Android 13 / SDK 33, `minSdk = 28`)  
> **Authoritative Spec:** [122_spec_on_device_vision_ipm_sensor_fusion.md](../../Implementations/07_PERCEPTION_AND_VALIDATION/122_spec_on_device_vision_ipm_sensor_fusion.md)  
> **Folder Purpose:** Living progression log and Architecture Decision Record (ADR) for all on-device vehicle detection, IPM, tracking, and radar–camera fusion work on the `Vision` branch.

---

## 1. Phase Progression Tracker

| Phase | Milestone | Status | Primary Documentation |
| :---: | :--- | :---: | :--- |
| **Phase 0** | Model Selection, Live Camera Harness & `Vision` Card | **Top 3 Shortlisted (`5m Gate` Pending)** | [01_PHASE0_MODEL_BENCHMARK_AND_VISION_CARD.md](01_PHASE0_MODEL_BENCHMARK_AND_VISION_CARD.md) · [02_PHASE0_BENCHMARK_ANALYSIS_AND_SELECTION.md](02_PHASE0_BENCHMARK_ANALYSIS_AND_SELECTION.md) |
| **Phase 1** | Production Non-Blocking Detector & Live HUD Integration | Pending Phase 0 Gate | — |
| **Phase 2** | On-Device IPM (`VisionIpmProjector`) & 2D Ground Tracker | Pending Phase 1 | — |
| **Phase 3** | Radar–Camera Track Fusion & Stray-Track Suppression | Pending Phase 2 | — |
| **Phase 4** | Optional `vision_tracks.csv` Logging & Road Validation | Pending Phase 3 | — |

---

## 2. Architecture & Engineering Decision Log

| ID | Date | Area | Decision | Rationale & Alternatives Considered |
| :-: | :--- | :--- | :--- | :--- |
| **D-01** | 2026-12-08 | Acceptance Gate | Tightened Phase 0 latency target from `< 35 ms` (Spec 122) to **`<= 30.0 ms`** (mean & P95) over a 5-min live-camera run with `< +2.0°C` battery rise. | Leaves headroom for 30 FPS camera (`33.3 ms` period), 20 Hz radar, and downstream Phase 2–3 IPM/fusion math on `SM-M325F`. |
| **D-02** | 2026-12-08 | Inference Runtime | Selected **Google AI Edge LiteRT** (`com.google.ai.edge.litert:litert:1.4.1`, `litert-gpu:1.4.1`, `litert-gpu-api:1.4.1`) behind a swappable `VisionDetector` interface, with `noCompress += "tflite"` for zero-copy `FileChannel.map`. | Modern drop-in successor to `org.tensorflow:tensorflow-lite` with updated ARM NEON INT8 XNNPACK kernels and `GpuDelegate` support. |
| **D-03** | 2026-12-08 | Harness & UI | Added a dedicated **`Vision`** Cockpit tab (`CockpitTab.VISION`) running on the **live Camera2 feed** only (no static image fixture harness). | Live Camera2 YUV tap tests real-world HAL surface budget, ISP rotation, YUV→RGB preprocessing, and thermal behavior under authentic conditions. |
| **D-04** | 2026-12-08 | Camera2 Safety | `VisionFrameTap` attaches a 3rd `YUV_420_888` `ImageReader` (`maxImages = 2`) **only when Vision is ON**, and `CameraEngine.setVisionAnalysisSurface` refuses session restarts while `MediaRecorder` is active or pending. | Guarantees `0` HAL/CPU/memory overhead when Vision is OFF and prevents mid-recording `CameraCaptureSession` resets. |
| **D-05** | 2026-12-08 | EfficientDet Asset | Switched from `mediapipe-models/.../efficientdet_lite0.tflite` (2 raw anchor tensors `[1, 19206, 90]` + `[1, 19206, 4]`) to official TF Task Library **`lite-model_efficientdet_lite0_detection_metadata_1.tflite`** (`4.56 MB`). | The MediaPipe raw model omits `TFLite_Detection_PostProcess` (expects C++ Task NMS). The TF Task/RPi metadata model includes built-in 4-tensor NMS (`[1, 25, 4]`, `[1, 25]`, `[1, 25]`, `[1]`), keeping `SsdOutputDecoder` unified and fast. |
| **D-06** | 2026-12-08 | SSD Tensor Mapping | Explicitly mapped `StatefulPartitionedCall:1` -> scores & `:2` -> classes (vs `TFLite_Detection_PostProcess:1` -> classes & `:2` -> scores), plus a runtime descending-score + `> 1.05f` sanity guard. | Probing `efficientdet_lite0_int8.tflite` on `bus.jpg` revealed `:1` and `:2` are swapped relative to classic `TFLite_Detection_PostProcess`. Without this guard, `person` (`0`) and `bicycle` (`1`) detections would swap class/score. |
| **D-07** | 2026-12-08 | YOLO26n Export | Exported `tools/vision/models/yolo26n.pt` via **`YOLO -> ONNX -> onnx2tf -> TFLiteConverter` (Dynamic-Range INT8 weights, FP32 I/O, `2.67 MB`)** inside an isolated `vision-export` Conda env. | Ultralytics `format="tflite"` asserts Linux/macOS only. Full INT8 PTQ collapsed `yolo26n`'s sigmoid class head (`max = 0.0` on `bus.jpg`), whereas Dynamic-Range INT8 preserved `0.846` max class score (matching ONNX `0.846`) at `2.67 MB`. `cv313` and `roadsense-mcap` Conda envs were left untouched. |
| **D-08** | 2026-12-08 | Preprocessing | Built single-pass fixed-point `YuvLetterboxPreprocessor` with precomputed 256-entry `INT8` / `FLOAT32` quantization LUTs and `rxMap`/`ryMap` coordinate tables. | Eliminates per-frame `Bitmap` allocations, floating-point per-pixel math, and GC pauses. |
| **D-09** | 2026-12-08 | Delegate Policy | Benchmarked **XNNPACK 4-thread CPU** vs **GPU Delegate v2** (quantized allowed); any GPU init/op failure explicitly reports `"GPU Fallback -> XNNPACK 4T"` instead of failing silently. | Ensures Phase 0 benchmark CSV numbers reflect the *actual* execution backend rather than misattributing CPU fallback timings to GPU. |
| **D-10** | 2026-12-08 | Thermal Policy | Enforced `VisionThermalGuard`: `10 Hz` nominal, `5 Hz` on `ThermalSeverity.LIGHT`, auto-pause on `MODERATE` or battery `>= 43.0°C`. | Protects the `48.0°C` recording thermal cutoff on `SM-M325F`. |
| **D-11** | 2026-12-08 | Thread Scheduling | Moved `Vision-Grab` and `Vision-Infer` from `THREAD_PRIORITY_BACKGROUND` (`+10`) to `THREAD_PRIORITY_DEFAULT` (`0`), and added a Phase 0 bench `Bypass >43°C` switch + `VisionTrace` toggleable per-frame logs. | `BACKGROUND` priority pins threads to LITTLE cores on Exynos/MediaTek, inflating latency; `DEFAULT` stays strictly below Camera (`-8`) and Radar (`-19`). |
| **D-12** | 2026-12-08 | Preprocessor & UI | Replaced 307,200 single-element `DirectByteBuffer.put()` calls in `YuvLetterboxPreprocessor` with precomputed row/col coordinate tables + heap `ByteArray`/`FloatArray` bulk copy (`NO NDK` in local SDK), and throttled `VisionDashboardCard` `benchmarkSnapshot` (`1 Hz`) & telemetry text (`2 Hz`). | Initial M32 logs (`phase0_m32_results.csv`) showed `pre = 32–37 ms` (`UINT8`) / `65–70 ms` (`FLOAT32`) and `UiPerf drawP50 = 16–25 ms` from per-frame Compose updates. |
| **D-13** | 2026-12-08 | 4th Benchmark Model | Added **`SSD-MobileNetV1 Quant`** (`ssd_mobilenet_v1_quant.tflite`, `300×300` UINT8, `3.99 MiB`) alongside `MobileNetV3-SSD`, `EfficientDet-Lite0`, and `YOLO26n` in a 2×2 model picker. | `MobileNetV3-SSD` (`6.86 MiB`) achieved `41.24 ms` inference on `GPU v2`; testing the smaller `300×300` MobileNetV1 Quant checks whether `Total <= 30.0 ms` is achievable on `SM-M325F`. |
| **D-14** | 2026-12-08 | YOLO26n FP16 & Standalone Bench | Exported **`YOLO26n FP16`** (`yolo26n_fp16.tflite`, `4.73 MiB`, `0.8456` on `bus.jpg`) alongside `YOLO26n INT8` (`2.55 MiB`), and ran standalone benchmarks without ADB/screen mirroring. | Disconnecting ADB/screen mirroring eliminated ~20 ms Mali-G52 contention (`YOLO26n` infer dropped `67.3 ms -> 46.6–47.9 ms`). Both INT8 (`59.03 ms`, `P95 77.56 ms`) and FP16 (`60.27 ms`, `P95 83.38 ms`) hit `~9.4–9.5 FPS` at `0.00°C` ΔT. |
| **D-15** | 2026-12-08 | MobileNetV4 Role | Evaluated `MobileNetV4-Conv-S` (`0.44 GFLOPs`) and deferred it to **Stage-2 crop/scene classification** (not Stage-1 detection). | Public TF Model Garden / Hugging Face `timm` releases for MobileNetV4 are ImageNet-1K classification backbones without drop-in COCO bounding-box `.tflite` weights; Stage-1 road detection stays on `YOLO26n` / `MobileNetV3-SSD`. |
