# Phase 0 Implementation Plan — On-Device Vision Model Benchmark & `Vision` Card

> **Plan ID:** `123` (implements Phase 0 of [Spec 122](122_spec_on_device_vision_ipm_sensor_fusion.md))  
> **Branch:** `Vision`  
> **Target Baseline:** Samsung Galaxy M32 (`SM-M325F`, `Mali-G52 MC2`, Android 13 / SDK 33, `minSdk = 28`)  
> **Status:** Drafted — Awaiting User Review & Go-Ahead  

---

## 1. Goal & Phase 0 Acceptance Gates

Build a toggleable, zero-interference **live-camera Vision Benchmark & Model Selection harness** inside a dedicated new **`Vision` Cockpit Card** (`CockpitTab.VISION`) to empirically select the winning on-device object detector and execution delegate on `SM-M325F` before proceeding to Phase 1–4 (IPM, tracking, and radar–camera fusion).

### Acceptance Gates (Updated per User Direction)
| Metric | Phase 0 Pass Gate | Notes |
| :--- | :---: | :--- |
| **End-to-End Inference Latency** | **`<= 30.0 ms`** (mean & P95) | Includes `YUV→RGB + rotation + letterbox preprocess` (`< 2 ms` target) + `interpreter.run` + `decode/NMS`. Tightened from Spec 122's `< 35 ms`. |
| **Thermal Stability** | **`< +2.0°C`** battery temp rise over **5-min live run** | Measured at `10 Hz` target inference cadence; must respect `ThermalMonitor` auto-throttle (`LIGHT` -> `5 Hz`) and auto-pause (`MODERATE` / `>= 43°C`) well below the `48°C` recording cutoff. |
| **Vehicle Recall (Live Camera)** | Reliable visual recall on road classes | `person`, `bicycle`, `car`, `motorcycle`, `bus`, `truck` — specifically verifying two-wheelers & near/mid-range (`5–35 m`) vehicles. |
| **Zero-Interference When OFF** | `0` HAL / `0` UART / `0` MP4 / `0` UI regression | When Vision is OFF (default), the 3rd Camera2 `ImageReader` surface is **not attached** at all. |

---

## 2. Candidate Models & Acquisition Strategy

All three models will be bundled uncompressed under `app/src/main/assets/models/` (`androidResources { noCompress += "tflite" }`) so they load via zero-copy `FileChannel.map`.

| # | Model Asset | Architecture & Resolution | Acquisition Strategy | Expected Output Format |
| :-: | :--- | :--- | :--- | :--- |
| **1** | `ssd_mobilenet_v3_int8.tflite` | **MobileNetV3-SSD / SSDLite** (`320×320`, INT8/UINT8 COCO) | **Direct download** from Google TensorFlow Detection Model Zoo (`ssd_mobilenet_v3_small_coco_2020_01_14.tar.gz` -> `model.tflite`, verifying INT8 quantization & input tensor; fallback: official TF/MediaPipe quantized `ssd_mobilenet_v2` INT8 if v3 tarball is FP32-only). | Built-in `TFLite_Detection_PostProcess` 4 tensors: `boxes [1,N,4]`, `classes [1,N]`, `scores [1,N]`, `count [1]` |
| **2** | `efficientdet_lite0_int8.tflite` | **EfficientDet-Lite0** (`320×320`, INT8 COCO, `~4.6 MB`) | **Direct download** from official Google MediaPipe GCS bucket: `https://storage.googleapis.com/mediapipe-models/object_detector/efficientdet_lite0/int8/latest/efficientdet_lite0.tflite` | Built-in `TFLite_Detection_PostProcess` 4 tensors (`boxes`, `classes`, `scores`, `count`) |
| **3** | `yolo26n_int8.tflite` | **Ultralytics YOLO26n** (`320×320`, INT8 COCO, `~2.8–3.6 MB`) | **Export from existing local `tools/vision/models/yolo26n.pt`** (verified `End2End = True`, output `[1, 300, 6]`!). | **End-to-End NMS-free `[1, 300, 6]`** (`[x1, y1, x2, y2, score, class_id]`) — eliminates custom NMS latency! Decoder also supports `[1, 84, N]` + NMS fallback if `yolo11n_int8.tflite` is swapped in. |

### Reproducible Model Preparation Script
Create `tools/vision/prepare_android_models.py`:
- Downloads `efficientdet_lite0_int8.tflite` and `ssd_mobilenet_v3_int8.tflite` directly into `app/src/main/assets/models/` with SHA-256 verification.
- Exports `tools/vision/models/yolo26n.pt` -> `yolo26n_int8.tflite` (`imgsz=320`, `int8=True`, representative road calibration frames or COCO128 fallback).
- Note: Inspection of local Conda env `cv313` showed `ultralytics 8.4.95` and `torch 2.1.1+cu121` are installed, while `tensorflow` / `onnx` / `onnx2tf` are not yet installed. To avoid disturbing `cv313` or `roadsense-mcap`, the script will check export prerequisites and support running YOLO TFLite INT8 export inside a clean isolated export env (or installing only the required converter packages if approved) and will inspect & print every `.tflite` model's exact input/output tensor shapes, data types, and quantization `(scale, zeroPoint)` into `app/src/main/assets/models/models_manifest.json`.

---

## 3. Architecture & Data Flow (Phase 0 Scope)

```mermaid
flowchart TD
    CAM["Camera2 (30 FPS Hardware)"] --> PREV["Persistent AutoFitSurfaceView (HWC 0ms copy)"]
    CAM --> REC["MediaRecorder Surface (when recording)"]
    CAM -. "Only when Vision ON & Idle" .-> TAP["VisionFrameTap (ImageReader 640x360 YUV_420_888, maxImages=2)"]
    TAP -->|"Vision-Grab thread (<1.5ms copy + image.close)"| GATE{"Drop-When-Busy + Cadence + ThermalGuard"}
    GATE -->|"Pre-allocated YuvScratchBuffer"| PRE["YuvLetterboxPreprocessor (Fused Rotate + YUV->RGB + Letterbox -> ByteBuffer)"]
    PRE -->|"Vision-Infer thread (BACKGROUND priority)"| DET["TfliteVisionDetector (LiteRT: XNNPACK 4T vs GPU v2)"]
    DET --> DEC["SsdOutputDecoder / YoloOutputDecoder (Zero-GC, Un-letterbox)"]
    DEC --> BENCH["VisionBenchmarkRunner (p50/p95/mean, ΔTemp, CSV export)"]
    DEC --> OVERLAY["VisionDetectionOverlay (Direct Canvas, 0 Compose recompositions)"]
```

---

## 4. Detailed Component Changes

### 4.1 Gradle & LiteRT Dependencies
- **Modify `gradle/libs.versions.toml` and `app/build.gradle.kts`:**
  - Add LiteRT runtime + GPU delegate (`com.google.ai.edge.litert:litert:1.4.1`, `litert-gpu:1.4.1`, `litert-gpu-api:1.4.1` — preserves `org.tensorflow.lite.Interpreter` + `GpuDelegate` APIs with newest ARM NEON INT8 XNNPACK kernels; fallback to `org.tensorflow:tensorflow-lite:2.17.0` + `tensorflow-lite-gpu:2.17.0` if needed during Gradle sync).
  - Add `androidResources { noCompress += "tflite" }` inside `android { ... }` so `.tflite` assets are never compressed in the APK.

### 4.2 Camera2 Non-Blocking Vision Surface Hook
- **Modify `app/src/main/java/com/bajajauto/roadsense/camera/CameraEngine.kt`:**
  - Add `@Volatile private var visionAnalysisSurface: Surface? = null` and `setVisionAnalysisSurface(surface: Surface?)`:
    - Queries `CameraCharacteristics.INFO_SUPPORTED_HARDWARE_LEVEL` and `SCALER_STREAM_CONFIGURATION_MAP` via a helper `querySupportedVisionTapSize(targetW = 640, targetH = 360): Size` (preferring exact `640×360` 16:9 YUV, falling back to closest `<= 640×480` supported size).
    - Exposes `getCurrentEffectiveSensorRotation(): Int` (reusing the existing `getEffectiveSensorRotation(chars)` logic so live frames are rotated upright in Portrait `0°`, Landscape `90°`, and Reverse Landscape `270°` dash-mount).
    - Includes `visionAnalysisSurface?.takeIf { it.isValid }` inside `createCaptureSession()` (`surfaces.add(it)` and `requestBuilder.addTarget(it)`).
    - **Recording Safety Guard:** If `isRecordingVideo || isPendingVideoRecording`, `setVisionAnalysisSurface(...)` refuses to call `restartSession()` mid-recording (returning `false` and logging a warning) so `MediaRecorder` is never disturbed. Vision must be toggled before recording or when idle in Phase 0.
    - When `surface == null`, detaches cleanly and restarts the preview session only if a vision surface was previously bound.

### 4.3 New `com.bajajauto.roadsense.vision` Package
- **New `vision/VisionModels.kt`:**
  - `VisionModelSpec` enum (`MOBILENET_V3_SSD`, `EFFICIENTDET_LITE0`, `YOLO26N`) with `assetPath`, `shortLabel`, `inputSize = 320`, `decoderType`.
  - `VisionDelegateMode` enum (`XNNPACK_CPU_4T`, `GPU_DELEGATE_V2`).
  - `VisionDetection(classId, label, confidence, left, top, right, bottom)` (normalized `[0..1]` in display coordinates, filtered to `{person, bicycle, car, motorcycle, bus, truck}`).
  - `VisionFrameResult(frameTimestampNs, detections, preprocessMs, inferMs, postprocessMs, totalMs, modelSpec, requestedDelegate, activeDelegateLabel, droppedBusyDelta)`.
  - `VisionBenchmarkSnapshot` & `VisionBenchmarkResult` (complete stats + pass/fail flags for `<= 30 ms` and `< +2.0°C`).
- **New `vision/VisionFrameTap.kt`:**
  - Owns `ImageReader(tapW, tapH, ImageFormat.YUV_420_888, maxImages = 2)` and `HandlerThread("Vision-Grab", Process.THREAD_PRIORITY_BACKGROUND)`.
  - Pre-allocates `YuvFrameScratchBuffer` (flat Y/U/V byte arrays + row/pixel strides + dimensions + `timestampNs` + `rotationDeg`).
  - Lock-free drop-when-busy gate (`AtomicBoolean` `inFlight`) + cadence throttle (`minIntervalNs`) + thermal pause check. Copies YUV planes and calls `image.close()` in `< 1.5 ms`.
- **New `vision/preprocess/YuvLetterboxPreprocessor.kt`:**
  - Zero-GC single-pass fixed-point `YUV_420_888 -> RGB + 0°/90°/180°/270° rotation + aspect-preserving letterbox resize` directly into a pre-allocated direct `ByteBuffer`.
  - Supports `UINT8` (`0..255`), `INT8` (quantized via 256-entry precomputed LUT — zero float math per pixel), and `FLOAT32` (`[0..1]` via 256-float LUT).
  - Returns `LetterboxTransform` for exact un-letterboxing of output coordinates back into `[0..1]` viewfinder space.
- **New `vision/detector/VisionDetector.kt` & `vision/detector/TfliteVisionDetector.kt`:**
  - Swappable `VisionDetector` interface + LiteRT/TFLite implementation.
  - Configures `Interpreter.Options`:
    - `XNNPACK_CPU_4T`: `numThreads = 4`, `useXNNPACK = true`.
    - `GPU_DELEGATE_V2`: attaches `GpuDelegate` (with quantized model support enabled via `GpuDelegateFactory.Options` / `CompatibilityList`); catches unsupported-op exceptions and cleanly falls back to XNNPACK while reporting `activeDelegateLabel = "GPU Fallback -> XNNPACK"` so benchmark logs never hide silent fallbacks.
  - Pre-allocates input `ByteBuffer` and output arrays once in `load()`.
- **New `vision/detector/VisionOutputDecoders.kt`:**
  - Pure-Kotlin, JVM-testable decoders with pre-allocated reusable buffers:
    - `SsdOutputDecoder`: parses 4-tensor `TFLite_Detection_PostProcess` (`[ymin, xmin, ymax, xmax]`, handles COCO label offset, un-letterboxes, filters to the 6 road classes).
    - `YoloOutputDecoder`: auto-detects end-to-end `[1, 300, 6]` (YOLO26n, NMS-free) vs `[1, 84, N]` (YOLOv8/11 fallback with fast class-aware greedy NMS), handles INT8/UINT8 output dequantization, normalized vs pixel box scaling, un-letterboxing, and road class filtering.
- **New `vision/VisionThermalGuard.kt`:**
  - Evaluates `ThermalSeverity` + `batteryTempC`:
    - `NOMINAL` (`< 40°C`): `10 Hz` (`100 ms`).
    - `LIGHT`: throttles to `5 Hz` (`200 ms`).
    - `MODERATE` (`>= 43°C`) or higher: auto-pauses inference (`VisionThermalState.PAUSED`).
- **New `vision/benchmark/VisionBenchmarkRunner.kt` & `vision/VisionPipelineController.kt`:**
  - Coordinates `VisionFrameTap` -> `Vision-Infer` (`HandlerThread`, `Process.THREAD_PRIORITY_BACKGROUND`) -> `TfliteVisionDetector` -> `VisionBenchmarkRunner`.
  - Runs timed live-camera bench runs (`60 s` quick sanity or `300 s` official 5-minute Phase 0 gate) with a `20`-frame warmup window discarded from latency stats.
  - Computes exact `mean`, `p50`, `p95`, `max` for `preprocessMs`, `inferMs`, `postprocessMs`, `totalMs`, `effectiveFps`, `droppedBusyFrames`, `avgDetections`, `startTempC`, `endTempC`, `peakTempC`, `deltaTempC`, `passLatency30ms`, `passThermal2C`.
  - Appends every completed bench run to `/sdcard/Android/data/com.bajajauto.roadsense/files/app_logs/vision_benchmark_results.csv` and logs a structured summary via `AppLogger.i("VisionBenchmark", ...)`.

### 4.4 ViewModel Wiring & New **`Vision`** Card UI
- **Modify `app/src/main/java/com/bajajauto/roadsense/ui/RadarViewModel.kt`:**
  - Instantiate `VisionPipelineController` lazily/cleanly (0 overhead when OFF; releases resources in `onCleared()`).
  - Forward `ThermalSeverity` & `batteryTempC` updates into `VisionThermalGuard`.
  - Expose UI StateFlows: `visionUiState` (enabled, selectedModel, selectedDelegate, activeDelegateLabel, confidenceThreshold, thermalState, benchmarkSnapshot, completedRuns, errorMessage) and high-frequency `latestVisionResult: StateFlow<VisionFrameResult?>` (collected only inside `VisionDetectionOverlay` DrawScope).
  - Automatically pause/detach vision tap if the user leaves the `Vision` tab while in Phase 0 (preventing accidental background drain during normal logging).
- **Modify `app/src/main/java/com/bajajauto/roadsense/ui/MainActivity.kt`:**
  - Add `VISION("Vision", Icons.Default.Visibility)` to `CockpitTab`.
  - Mount `VisionDashboardCard(viewModel = viewModel, isCurrentTabProvider = { currentTabIndex == CockpitTab.VISION.ordinal })` inside the `when (CockpitTab.entries[currentTabIndex])` host.
- **New `ui/components/VisionDetectionOverlay.kt`:**
  - Direct `Canvas` + `.graphicsLayer()` with hoisted `Paint` / `RectF` (zero allocations per draw, zero Compose recomposition).
  - Draws color-coded vehicle bounding boxes, class + confidence pills, and a compact top-left HUD bar (`AI: 10.0 FPS | 18.4ms (1.2+16.8+0.4) | 3 obj | 34.2°C`).
- **New `ui/screens/VisionDashboardCard.kt`:**
  - Dual-orientation layout mirroring `CameraDashboardCard.kt`:
    - **Landscape:** Left `0.55f` live camera viewport (`Modifier.bindPersistentCameraViewport(slotId = "VisionLandscape", ...)` + `VisionDetectionOverlay`), Right `0.45f` flat scrollable benchmark & detector controls.
    - **Portrait:** Top live camera viewport (`16:9` / `aspectRatio`) + `VisionDetectionOverlay`, Bottom scrollable controls.
  - Controls (strictly enforcing `GEMINI.md` §5.6: `Modifier.weight(1f)` + `maxLines = 1` + `TextOverflow.Ellipsis` on flexible texts; `maxLines = 1, softWrap = false` on every button/chip/badge):
    1. **Header & Master Toggle:** `Vision Pipeline` status badge (`OFF` / `LIVE` / `BENCH 03:42` / `THRM PAUSED`) + ON/OFF switch.
    2. **Model Picker:** `MobileNetV3` | `EffDet-Lite0` | `YOLO26n` chips.
    3. **Delegate Picker:** `XNNPACK 4T` | `GPU v2` chips + active delegate indicator (surfaces any GPU fallback explicitly).
    4. **Live Telemetry Strip:** `Pre`, `Infer`, `Post`, `Total ms` (color-coded green `<= 30 ms`, amber `30–40 ms`, red `> 40 ms`), effective FPS, battery temp & `ΔT`.
    5. **Confidence Slider:** `0.20`–`0.60` (default `0.30`).
    6. **Benchmark Controls:** `60s Quick` | `5m Gate` | `Stop` buttons + progress bar + **Completed Runs Comparison Table** (`Model / Delegate | Mean / P95 ms | ΔT | FPS | PASS/FAIL`).

---

## 5. Verification Plan

### 5.1 Automated Verification (Executed by Agent after Approval)
1. **Model Export & Manifest Validation:**
   - Run `tools/vision/prepare_android_models.py` and verify all 3 `.tflite` files exist in `app/src/main/assets/models/`, are non-empty, and report valid INT8/UINT8 input/output tensor signatures.
2. **JVM Unit Tests (`./gradlew testDebugUnitTest` using JBR `JAVA_HOME`):**
   - `YuvLetterboxPreprocessorTest`: YUV420→RGB fixed-point accuracy, `0°/90°/180°/270°` rotation correctness, letterbox padding & inverse coordinate mapping (`< 1 px` error), INT8/UINT8/FP32 LUT checks.
   - `VisionOutputDecoderTest`: `SsdOutputDecoder` 4-tensor parsing + COCO road-class filtering; `YoloOutputDecoder` end-to-end `[1, 300, 6]` + `[1, 84, N]` NMS fallback + quantized dequantization.
   - `VisionThermalGuardTest`: `NOMINAL -> 10 Hz`, `LIGHT -> 5 Hz`, `MODERATE / >= 43°C -> PAUSED`.
   - `VisionBenchmarkStatsTest`: warmup exclusion, p50/p95/mean calculation, `<= 30 ms` and `< +2.0°C` gate logic, CSV formatting.
3. **Debug Build Verification (`./gradlew assembleDebug` using JBR `JAVA_HOME`):**
   - Confirm clean APK compilation and verify `.tflite` assets are stored uncompressed (`STORED`) inside `app-debug.apk`. *(Agent will NOT run `adb install` per `GEMINI.md` Rule 5.)*

### 5.2 On-Device `SM-M325F` Benchmark Protocol (Executed by User)
1. Build & install on Samsung Galaxy M32 (`SM-M325F`) and open the new **`Vision`** card.
2. **Zero-Interference Check:** Verify with Vision OFF that normal Camera/SBS/Radar preview & MP4 recording behave identically to `main`.
3. **Quick Screening (`60s Quick` × 6 cells):** Test all 3 models × 2 delegates (`XNNPACK 4T`, `GPU v2`) on live camera view; check live bounding boxes and delegate fallback status.
4. **Official Phase 0 Gate (`5m Gate` / 300 s):** Run the top contenders (with short cooldown between runs) to confirm `mean & P95 <= 30 ms`, `ΔT < +2.0°C`, and vehicle recall.
5. Pull `/sdcard/Android/data/com.bajajauto.roadsense/files/app_logs/vision_benchmark_results.csv` to record the winning model + delegate and greenlight Phase 1.

---

## 6. Risk Notes & Open Decisions to Confirm Before Coding
1. **YOLO26n INT8 TFLite Export Dependencies:** Exporting `tools/vision/models/yolo26n.pt` to INT8 `.tflite` requires `onnx`, `onnx2tf`, and `tensorflow` (none currently in `cv313`). We can either create a tiny dedicated Conda env (e.g., `vision-export`) for the one-time export so `cv313` remains untouched, OR check if a pre-exported `yolo11n_int8.tflite` / `yolo26n_int8.tflite` is preferred.
2. **MobileNetV3-SSD Quantization Check:** The classic TF Zoo `ssd_mobilenet_v3_small_coco_2020_01_14` tarball ships a float/dynamic `model.tflite`; if it is not full INT8, we should confirm whether you want us to (a) use official **INT8 `ssd_mobilenet_v2` / `ssd_mobilenet_v1_quant`** direct download, or (b) run post-training INT8 quantization on `ssd_mobilenet_v3` via the export script.
