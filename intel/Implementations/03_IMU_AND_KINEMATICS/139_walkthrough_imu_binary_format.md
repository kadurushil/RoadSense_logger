# Plan #139 Walkthrough — Binary IMU Format (`imu/imu_frames.bin`)

> **Status:** Implemented & verified on Android JVM (`BUILD SUCCESSFUL`) and Python (`12/12` unit tests passing, `9/9` scripts compiled). All changes remain **uncommitted** awaiting your review.
> **Approved Plan:** [139_plan_imu_binary_format.md](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/03_IMU_AND_KINEMATICS/139_plan_imu_binary_format.md)

---

## 1. Summary of Changes

Replaced ASCII `String.format(Locale.US, ...)` CSV recording with a zero-allocation, ROS2-aligned little-endian binary format (`RIMM` v1):
- **16-byte header (`<4sHHII`):** `"RIMM"`, `version = 1`, `record_size = 68`, `flags = 0`, `reserved = 0`.
- **68-byte record (`<qq13f`):** `elapsed_realtime_ns` (`int64`), `wall_time_ms` (`int64`), `ax, ay, az, gx, gy, gz, qx, qy, qz, qw, lin_ax, lin_ay, lin_az` (`13 × float32`).
- **Crash-safe:** Partial trailing records `< 68` bytes left by sudden power loss are silently skipped on both Android and Python.
- **Full `.csv` fallback everywhere:** Every reader (Android `SessionSyncAuditor`, `SessionInfo`, and all Python pipelines/scripts) prefers `imu/imu_frames.bin` and transparently falls back to legacy `imu/imu_frames.csv`.

---

## 2. Files Created & Modified

### Android (Kotlin)
- [ImuRingBuffer.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/recording/ImuRingBuffer.kt) — Added `RIMM` v1 constants, `writeHeader(OutputStream)`, `Slot.writeBinary(ByteBuffer)`, and zero-alloc `drainBinaryTo(OutputStream, ByteBuffer, ...)`.
- [ImuSessionRecorder.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/recording/ImuSessionRecorder.kt) — Switched writer to `BufferedOutputStream` + reusable 128-slot `ByteBuffer` writing `imu/imu_frames.bin` (`START`, `SYNC_ANCHOR`, and `STOP` timeline paths updated).
- [SessionInfo.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/recording/SessionInfo.kt) — Emits `"imu/imu_frames.bin"` in `session_metadata.json` when present (or `"imu/imu_frames.csv"` for legacy sessions).
- [SessionSyncAuditor.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/recording/SessionSyncAuditor.kt) — Audits `imu/imu_frames.bin` in zero-alloc 64 KB aligned chunks with full `.csv` fallback.

### Shared Python Reader & Downstream Pipelines
- **[NEW]** [reader.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/imu/reader.py) — Single shared reader exporting `resolve_imu_path`, `count_imu_records` ($O(1)$ for `.bin`), `iter_imu_records` (64 KB chunked `struct.iter_unpack` + `.csv` fallback), and `is_binary_imu_file`.
- [__init__.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/imu/__init__.py) — Re-exports reader helpers and constants.
- [processor.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/imu/processor.py) — `ImuSessionProcessor.process_stream()` iterates via `iter_imu_records()`.
- [convert_session_to_mcap.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/convert_session_to_mcap.py) — Uses `resolve_imu_path()` and `count_imu_records()` for both `.bin` and `.csv`.
- [imu_aligner.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/CAN_Processing/imu_aligner.py) — `load_phone_imu_yaw()` uses `resolve_imu_path()` + `iter_imu_records()`.
- [session_reader.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_characterization/session_reader.py) — `_attach_imu_and_gnss()` supports both `.bin` and `.csv`.
- [sync_and_process_sessions.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/sync_and_process_sessions.py) — Checks `imu_frames.bin` OR `imu_frames.csv` for non-radar MCAP export.
- [session_health_check.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/scripts/session_health_check.py), [verify_raw_data_parity.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/scripts/verify_raw_data_parity.py), [cross_sensor_sync_engine.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/scripts/cross_sensor_sync_engine.py) — All use `resolve_imu_path()` + `iter_imu_records()` with 100/200 Hz awareness.

### Tests Updated / Added
- [ImuRingBufferTest.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/recording/ImuRingBufferTest.kt) — Binary 68-byte little-endian round-trip, overflow drop counting, wrap-around.
- [ImuSessionRecorderTest.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/recording/ImuSessionRecorderTest.kt) — Verifies `RIMM` v1 header, exact byte size (`16 + 2 * 68 = 152`), and decoded fields.
- [SessionSyncAuditorTest.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/recording/SessionSyncAuditorTest.kt) — Added `audit_readsBinaryImuFramesBin` (including 13 trailing crash bytes ignored cleanly); kept all legacy CSV tests intact.
- [SessionWriterDrainTest.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/recording/SessionWriterDrainTest.kt) — Updated `relativePath` to `imu/imu_frames.bin`.
- [test_imu_module.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/scripts/tests/test_imu_module.py) — Added `test_binary_rimm_reader_parity_and_truncation_tolerance` verifying `.bin` vs `.csv` parity, preference order, $O(1)$ count, and +17-byte crash truncation tolerance.
- [test_imu_aligner.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/CAN_Processing/tests/test_imu_aligner.py) — Added `test_load_phone_imu_yaw_supports_binary_and_csv_fallback`.

---

## 3. Verification Results

- **Android JVM Tests:** `./gradlew testDebugUnitTest --console=plain` (JBR `JAVA_HOME`) → **`BUILD SUCCESSFUL in 30s`** (zero warnings, all unit tests passing).
- **Python IMU & CAN Aligner Tests:** `conda run -n roadsense-mcap python -m unittest scripts/tests/test_imu_module.py tools/CAN_Processing/tests/test_imu_aligner.py -v` → **`Ran 12 tests in 0.561s — OK`** (including real legacy session cross-checks!).
- **Python Compile Check:** `conda run -n roadsense-mcap python -m py_compile ...` on all 9 modified Python files → **exit code 0**.

---

## 4. Note on `isNewFile` Check
To answer your comment on the plan: `isNewFile = !file.exists() || file.length() == 0L` was carried over directly from the original CSV recorder as a defensive guard so that if `startRecording()` were ever called twice on the same `SessionInfo` directory (e.g., in a unit test or recovery path), it won't inject a duplicate 16-byte `RIMM` header into the middle of the binary stream. During normal recording, `SessionManager` always creates a fresh timestamped folder so `isNewFile` is always `true`.
