# Phase 0 Technical Walkthrough — Model Benchmark & `Vision` Card

> **Implements:** Phase 0 of [Spec 122](../../Implementations/07_PERCEPTION_AND_VALIDATION/122_spec_on_device_vision_ipm_sensor_fusion.md) | [Plan 123](../../Implementations/07_PERCEPTION_AND_VALIDATION/123_plan_phase0_vision_model_benchmark.md)  
> **Decision Log:** [00_INDEX_AND_DECISION_LOG.md](00_INDEX_AND_DECISION_LOG.md)  
> **Benchmark Analysis:** [02_PHASE0_BENCHMARK_ANALYSIS_AND_SELECTION.md](02_PHASE0_BENCHMARK_ANALYSIS_AND_SELECTION.md)

---

## 1. Model Preparation & Verification (`tools/vision/prepare_android_models.py`)

Five candidate `.tflite` models (`300×300` / `320×320`) are stored uncompressed (`noCompress += "tflite"`) in `app/src/main/assets/models/` alongside [models_manifest.json](../../../app/src/main/assets/models/models_manifest.json).

| Model Asset | Size | Input Tensor | Output Tensors | `bus.jpg` Probe Result |
| :--- | :---: | :--- | :--- | :--- |
| `ssd_mobilenet_v3_int8.tflite` | `6.863 MiB` (`7,196,152 B`) | `[1, 320, 320, 3]` `uint8` (`scale=0.0078125, zp=128`) | `TFLite_Detection_PostProcess` (`[1,100,4]`, `:1` `[1,100]` classes, `:2` `[1,100]` scores, `:3` `[1]` count) | `person: 0.802`, `bus: 0.686` |
| `ssd_mobilenet_v1_quant.tflite` | `3.990 MiB` (`4,183,312 B`) | `[1, 300, 300, 3]` `uint8` (`scale=0.0078125, zp=128`) | `TFLite_Detection_PostProcess` (`[1,10,4]`, `:1` `[1,10]` classes, `:2` `[1,10]` scores, `:3` `[1]` count) | `person: 0.832`, `truck: 0.551` |
| `efficientdet_lite0_int8.tflite` | `4.352 MiB` (`4,563,519 B`) | `[1, 320, 320, 3]` `uint8` (`scale=0.0078125, zp=127`) | `StatefulPartitionedCall:3` (`[1,25,4]`), `:2` (`[1,25]` classes), `:1` (`[1,25]` scores), `:0` (`[1]` count) | `person: 0.801`, `bus: 0.773` |
| `yolo26n_int8.tflite` | `2.549 MiB` (`2,673,312 B`) | `[1, 320, 320, 3]` `float32` | `StatefulPartitionedCall:0` (`[1, 84, 2100]`, `float32`) | `max cls: 0.846` (`person`) |
| `yolo26n_fp16.tflite` | `4.730 MiB` (`4,959,876 B`) | `[1, 320, 320, 3]` `float32` | `StatefulPartitionedCall:0` (`[1, 84, 2100]`, `float32`) | `max cls: 0.8456` (`person`) |

### Export & Model Quirks Resolved
* **Windows YOLO Export Pipeline:** Ultralytics `8.4.230` blocks `format="tflite"` on Windows (`LiteRT export only supported on Linux x86 and macOS`). `prepare_android_models.py` runs `YOLO.export(format="onnx", imgsz=320, simplify=True)` -> `onnx2tf.convert(..., output_signaturedefs=True, not_use_opname_auto_generate=True)` -> `tf.lite.TFLiteConverter.from_saved_model(...)` inside an isolated `vision-export` Conda env (leaving `cv313` and `roadsense-mcap` untouched).
* **`onnx2tf` Numpy 2.x Workaround:** Monkeypatched `o2t_mod.download_test_image_data` with resized real images from `ultralytics/assets/*.jpg` to avoid `np.load(..., allow_pickle=False)` failure.
* **YOLO26n Quantization Findings:** Full INT8 PTQ (`inference_input_type = tf.int8`) collapsed `yolo26n`'s sigmoid class head (`max cls = 0.0` on `bus.jpg`). Using `Optimize.DEFAULT` (Dynamic-Range INT8 weights, FP32 I/O) and `supported_types = [tf.float16]` (FP16 weights, FP32 I/O) both preserved `0.846` max class score.
* **EfficientDet-Lite0 Tensor Ordering:** Switched from MediaPipe's raw-anchor model (`[1, 19206, 90]`) to `lite-model_efficientdet_lite0_detection_metadata_1.tflite` (`TFLite_Detection_PostProcess` compatible), and updated `TfliteVisionDetector` to distinguish `StatefulPartitionedCall:1` (scores) / `:2` (classes) from `TFLite_Detection_PostProcess:1` (classes) / `:2` (scores), backed by a runtime descending-score + `> 1.05f` sanity check.

---

## 2. On-Device Pipeline Architecture

### 2.1 Camera2 Non-Blocking Tap & Thread Scheduling
* **[CameraEngine.kt](../../../app/src/main/java/com/bajajauto/roadsense/camera/CameraEngine.kt):**
  * `querySupportedVisionTapSize(640, 360)` picks `640×360` `YUV_420_888` (or `640×480` on `SM-M325F` `hwLevel=0`).
  * `getCurrentEffectiveSensorRotation()` returns `0/90/180/270` display-aligned rotation (`180°` in reverse landscape dash mount).
  * `setVisionAnalysisSurface(surface)` binds/unbinds `visionAnalysisSurface` inside `createCaptureSession()`, and refuses session restarts while `isRecordingVideo || isPendingVideoRecording` is true.
* **[VisionFrameTap.kt](../../../app/src/main/java/com/bajajauto/roadsense/vision/VisionFrameTap.kt):**
  * Runs `ImageReader` (`maxImages = 2`) on `Vision-Grab` (`Process.THREAD_PRIORITY_DEFAULT`).
  * Gates frames via `isPausedProvider()`, `minIntervalNsProvider()` (`100 ms` at 10 Hz / `200 ms` at 5 Hz), and an atomic `isInferenceBusy` drop-when-busy lock.
  * Tracks `totalCallbacks`, `dispatchedFrames`, `droppedBusyFrames`, `droppedCadenceFrames`, `droppedPausedFrames`, `lastCopyMs`, and `lastFrameGapMs`.
  * Copies `Y/U/V` planes into pre-allocated `YuvFrameScratchBuffer` (`~3.5–6.0 ms` on `640×480`) and closes `Image` before posting to `Vision-Infer`.

### 2.2 High-Speed Pure-Kotlin Preprocessing & Decoding
* **[YuvLetterboxPreprocessor.kt](../../../app/src/main/java/com/bajajauto/roadsense/vision/preprocess/YuvLetterboxPreprocessor.kt):**
  * Local Android SDK has `NO NDK` / `NO CMAKE`, so preprocessing was optimized in pure Kotlin for zero external build dependencies.
  * **Key Optimization (15× Speedup: `31.9–34.1 ms -> 2.0–2.3 ms` on `UINT8`, `70.1 ms -> 6.6–7.7 ms` on `FLOAT32`):**
    1. Writes transformed pixels into a pre-allocated JVM `ByteArray` / `FloatArray` and performs a single bulk transfer into the direct `ByteBuffer` (`outputBuffer`), eliminating `307,200+` per-element JNI bounds checks.
    2. Precomputes `syRow0or180` / `sxCol0or180` / `sxRow90or270` / `yColOff90or270` coordinate tables on geometry/rotation change so the inner loop is branchless (no `when (normRot)`, divisions, or index clamps).
    3. Fills letterbox pad rows (`114` gray) via `System.arraycopy` and uses precomputed 256-entry `byteLut` / `floatLut` tables.
  * `LetterboxTransform.unletterboxX/Y` maps boxes back to `[0..1]` viewfinder coordinates.
* **[VisionOutputDecoders.kt](../../../app/src/main/java/com/bajajauto/roadsense/vision/detector/VisionOutputDecoders.kt):**
  * Filters strictly to RoadSense's 6 road classes: `person (0)`, `bicycle (1)`, `car (2)`, `motorcycle (3)`, `bus (5)`, `truck (7)`.
  * `SsdOutputDecoder` handles 4-tensor NMS outputs (`0.07–0.16 ms`); `YoloOutputDecoder` handles both end-to-end `[1, 300, 6]` and raw `[1, 84, 2100]` + class-aware greedy NMS (`IoU = 0.45`, `~1.9–4.7 ms`).

### 2.3 Swappable Detector, Thermal Guard, Trace Logging & Benchmark Runner
* **[TfliteVisionDetector.kt](../../../app/src/main/java/com/bajajauto/roadsense/vision/detector/TfliteVisionDetector.kt):**
  * Loads LiteRT `1.4.1` `Interpreter` via zero-copy `FileChannel.map`.
  * Supports `XNNPACK 4T` (`4` threads, `useXNNPACK = true`) and `GPU v2` (`CompatibilityList` + `setQuantizedModelsAllowed(true)`), explicitly surfacing `"GPU Fallback -> XNNPACK 4T"` if GPU init fails.
* **[VisionPipelineController.kt](../../../app/src/main/java/com/bajajauto/roadsense/vision/VisionPipelineController.kt) & [VisionThermalGuard.kt](../../../app/src/main/java/com/bajajauto/roadsense/vision/VisionThermalGuard.kt):**
  * Runs inference on `Vision-Infer` at `Process.THREAD_PRIORITY_DEFAULT` (avoiding `THREAD_PRIORITY_BACKGROUND` LITTLE-core pinning, while remaining below Camera `-8` and Radar `-19`).
  * Includes a Phase 0 bench `Bypass >43°C Thermal Pause` switch (default ON during Phase 0 benching; `48°C` recording safety in `ThermalMonitor` remains active) and a toggleable `VisionTrace` per-frame logger (`MODEL_LOAD` and `FRAME` events in `app_system.log`).
  * Throttles `benchmarkSnapshot` UI emissions to **`1 Hz`** to prevent Compose/Skia redraw overhead.
* **[VisionBenchmarkRunner.kt](../../../app/src/main/java/com/bajajauto/roadsense/vision/benchmark/VisionBenchmarkRunner.kt):**
  * Discards first `20` warmup frames; computes `mean`, `p50`, `p95`, `max` latency, `effective_fps`, `dropped_busy_frames`, `delta_temp_c`, and appends results to `/sdcard/Android/data/com.bajajauto.roadsense.debug/files/app_logs/vision_benchmark_results.csv`.

### 2.4 `Vision` Tab UI & Direct Canvas Overlay
* **[VisionDetectionOverlay.kt](../../../app/src/main/java/com/bajajauto/roadsense/ui/components/VisionDetectionOverlay.kt):** Direct `Canvas` + `.graphicsLayer()` with pre-allocated `Paint`/`RectF` reading `latestVisionResult` strictly in `DrawScope`.
* **[VisionDashboardCard.kt](../../../app/src/main/java/com/bajajauto/roadsense/ui/screens/VisionDashboardCard.kt) & [MainActivity.kt](../../../app/src/main/java/com/bajajauto/roadsense/ui/MainActivity.kt):**
  * Mounted as `CockpitTab.VISION` (`"Vision"`). Reuses `PersistentCameraViewportHost`, auto-disables Vision on tab exit, throttles `VisionLiveTelemetryCard` text updates to **`2 Hz`**, and exposes a 2×2 model grid (`MobileNetV3`, `MobileNetV1`, `EffDet-L0`, `YOLO26n-INT8`, `YOLO26n-FP16`), delegate selector, confidence slider, thermal bypass & `VisionTrace` switches, `60s Quick` / `5m Gate` / `Stop` buttons, and completed runs list.

---

## 3. Automated Verification & Build Results

* **JVM Unit Tests (`./gradlew testDebugUnitTest`):** **BUILD SUCCESSFUL** — all existing tests plus:
  * [YuvLetterboxPreprocessorTest.kt](../../../app/src/test/java/com/bajajauto/roadsense/vision/YuvLetterboxPreprocessorTest.kt) (aspect/letterbox, `90°` & `180°` rotations, `INT8`/`UINT8`/`FLOAT32`)
  * [VisionOutputDecodersTest.kt](../../../app/src/test/java/com/bajajauto/roadsense/vision/VisionOutputDecodersTest.kt) (`SsdOutputDecoder`, `YoloOutputDecoder` end-to-end + `84×N` NMS)
  * [VisionThermalGuardTest.kt](../../../app/src/test/java/com/bajajauto/roadsense/vision/VisionThermalGuardTest.kt) (`10 Hz` / `5 Hz` / `>= 43°C` pause)
  * [VisionBenchmarkRunnerTest.kt](../../../app/src/test/java/com/bajajauto/roadsense/vision/VisionBenchmarkRunnerTest.kt) (warmup exclusion, p50/p95, pass/fail gates, CSV row)
* **Debug APK (`./gradlew assembleDebug`):** **BUILD SUCCESSFUL** — all five `.tflite` assets verified uncompressed (`compress_type = 0`) alongside `libtensorflowlite_jni.so` and `libtensorflowlite_gpu_jni.so`.

---

## 4. ADB Log Pull Command (For Traffic Test Analysis)

```powershell
$adb = "C:\Users\rakadu1.AHEAD\AppData\Local\Android\Sdk\platform-tools\adb.exe"
& $adb pull /sdcard/Android/data/com.bajajauto.roadsense.debug/files/app_logs/vision_benchmark_results.csv intel/Vision/on_device_progression/phase0_m32_results.csv
```
