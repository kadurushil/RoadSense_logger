# Plan #139 — Binary IMU Format (`imu/imu_frames.bin`) Migration

## Goal Description

Eliminate the hidden CPU and GC hotspot in `ImuRingBuffer.Slot.formatCsv()` (which currently calls `String.format(Locale.US, ...)` 100–200 times/sec, allocating ~3,200+ heap objects/sec and running ASCII float formatting ~2,600 times/sec) by switching live IMU recording to a compact, zero-allocation, ROS2-aligned binary stream: **`imu/imu_frames.bin`**.

### Key Benefits
- **Zero heap allocations & zero float-to-ASCII CPU cost** on both `RoadSense-ImuThread` and `ImuSessionRecorder-Worker`.
- **>50% smaller files** (`~48 MB` → `~22 MB` for a long drive) and $O(1)$ frame counting via file size.
- **100% backward compatible** with all legacy `imu/imu_frames.csv` sessions across Android (`SessionSyncAuditor`, `SessionInfo`) and Python (MCAP conversion, `CAN_Processing`, custom tracker replay/characterization, and health-check scripts).

---

## Binary File Specification (`RIMM` v1)

### 1. 16-Byte File Header (Little-Endian)
| Offset | Size | Type | Value / Description |
| --- | --- | --- | --- |
| `0` | 4 B | `char[4]` | Magic bytes `"RIMM"` (`0x52, 0x49, 0x4D, 0x4D`) |
| `4` | 2 B | `uint16` | Format version = `1` |
| `6` | 2 B | `uint16` | Record size in bytes = `68` |
| `8` | 4 B | `uint32` | Flags = `0` (reserved) |
| `12` | 4 B | `uint32` | Reserved = `0` |

### 2. Fixed 68-Byte Record Layout (`struct` `<qq13f`, Little-Endian)
Maps 1:1 to `sensor_msgs/msg/Imu` + linear acceleration:

| Offset | Size | Type | Field |
| --- | --- | --- | --- |
| `0` | 8 B | `int64` | `elapsed_realtime_ns` (monotonic sync clock) |
| `8` | 8 B | `int64` | `wall_time_ms` (UTC epoch ms) |
| `16` | 12 B | `3 × float32` | `ax, ay, az` (raw accel, m/s²) |
| `28` | 12 B | `3 × float32` | `gx, gy, gz` (gyro, rad/s) |
| `40` | 16 B | `4 × float32` | `qx, qy, qz, qw` (orientation quaternion) |
| `56` | 12 B | `3 × float32` | `lin_ax, lin_ay, lin_az` (linear accel, m/s²) |

> [!NOTE]
> **Crash Resilience:** Because every record is a fixed 68 bytes, any partial trailing record `< 68` bytes left by a sudden power loss is cleanly ignored (`usable_bytes = ((file_size - 16) // 68) * 68`), just like `radar_frames.bin`.

---

## Architecture Flow

```mermaid
flowchart LR
    A[ImuManager 200Hz] -->|primitives| B[ImuRingBuffer 4096 slots]
    B -->|reusable 8KB ByteBuffer| C[imu/imu_frames.bin]
    C --> D[SessionSyncAuditor .bin + .csv fallback]
    C --> E[tools/imu/reader.py .bin + .csv fallback]
    E --> F[tools/imu/processor.py -> convert_session_to_mcap.py]
    E --> G[tools/CAN_Processing/imu_aligner.py]
    E --> H[tools/radar_characterization/session_reader.py]
    E --> I[scripts/* health & parity checks]
```

---

## User Review Required

> [!IMPORTANT]
> 1. **68-byte record (`elapsed_realtime_ns` + `wall_time_ms`) vs. 60-byte record:** Retaining `wall_time_ms` (68 bytes) keeps each binary record self-contained for standalone tools (`CAN_Processing`, `session_health_check.py`) without requiring `session_metadata.json`, while still cutting disk usage by >50% and eliminating 100% of ASCII formatting/GC.
> 2. **Appending on resume / existing file:** If `imu_frames.bin` already exists and is non-empty, `ImuSessionRecorder` will skip writing the 16-byte header and append records cleanly.

---

## Proposed Changes

### 1. Android Recording & Audit Core

#### [MODIFY] [ImuRingBuffer.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/recording/ImuRingBuffer.kt)
- Add `RECORD_SIZE_BYTES = 68` and `HEADER_SIZE_BYTES = 16` constants.
- Replace `Slot.formatCsv(sb)` and `drainTo(BufferedWriter, StringBuilder, ...)` with zero-allocation binary packing:
  - `Slot.writeBinary(buf: ByteBuffer)` puts `elapsedRealtimeNs`, `wallTimeMs`, and all 13 `Float`s in little-endian order.
  - `drainBinaryTo(output: OutputStream, batchBuf: ByteBuffer, maxBatch: Int = 128, ...)` packs up to 128 slots (`8,704` bytes) into a single reusable `ByteBuffer` (`ByteArray` backing) and performs **one** `output.write(batchBuf.array(), 0, batchBuf.position())` syscall per batch.

#### [MODIFY] [ImuSessionRecorder.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/recording/ImuSessionRecorder.kt)
- Change output filename constant to `IMU_BIN_NAME = "imu_frames.bin"` (keeping `IMU_CSV_NAME = "imu_frames.csv"` only if referenced by legacy tests, or updating tests cleanly).
- Replace `BufferedWriter(FileWriter(...))` with `BufferedOutputStream(FileOutputStream(file, true), BUFFER_SIZE)` (`64 KB`).
- On new/empty file, write the 16-byte `RIMM` v1 header and flush.
- Allocate one reusable `ByteBuffer.allocate(ImuRingBuffer.RECORD_SIZE_BYTES * 128).order(ByteOrder.LITTLE_ENDIAN)` on the worker thread and drain via `ringBuffer.drainBinaryTo(...)`.
- Update `sessionManager?.recordTimelineEvent(..., relativePath = "$IMU_DIR_NAME/$IMU_BIN_NAME", ...)` for `START`, `SYNC_ANCHOR`, and `STOP`.

#### [MODIFY] [SessionInfo.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/recording/SessionInfo.kt)
- In `toMetadataJson()`, check `File(imuDir, "imu_frames.bin").exists()` first and emit `"imu/imu_frames.bin"` in `streamsArray` (falling back to `"imu/imu_frames.csv"` if only the legacy CSV exists).

#### [MODIFY] [SessionSyncAuditor.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/recording/SessionSyncAuditor.kt)
- Check `File(sessionInfo.imuDir, "imu_frames.bin")` first:
  - Validate 16-byte `RIMM` v1 header, then stream 68-byte records in `64 KB` chunks (`FileInputStream` + `ByteBuffer`) reading only `elapsedRealtimeNs` (`buf.getLong(offset)`) with zero `String` allocations.
- Fall back to `imu_frames.csv` if `imu_frames.bin` is absent (full backward compatibility).

---

### 2. Shared Python Binary Reader & Downstream Pipeline

To avoid duplicating binary header/chunk decoding across 7 Python modules, introduce one shared reader module used everywhere:

#### [NEW] [reader.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/imu/reader.py)
- `IMU_MAGIC = b"RIMM"`, `IMU_VERSION = 1`, `IMU_HEADER_SIZE = 16`, `IMU_RECORD_SIZE = 68`, `IMU_RECORD_STRUCT = struct.Struct("<qq13f")`.
- `resolve_imu_path(session_dir: str) -> Tuple[Optional[str], bool]`: checks `imu/imu_frames.bin` (then root `imu_frames.bin`), falling back to `imu/imu_frames.csv` (then root `imu_frames.csv`). Returns `(path, is_binary)`.
- `count_imu_records(imu_path: str) -> int`: $O(1)$ `(os.path.getsize(path) - 16) // 68` for `.bin` (after verifying magic), or fast newline count for `.csv`.
- `iter_imu_records(imu_path: str) -> Generator[Tuple[int, Optional[int], float, float, float, float, float, float, float, float, float, float, float, float, float], None, None]`:
  - Reads `.bin` in 64 KB aligned chunks (`68 * 960 = 65,280` bytes) via `IMU_RECORD_STRUCT.iter_unpack(...)`, cleanly ignoring any truncated tail bytes `< 68`.
  - Falls back to `csv.DictReader` when given a `.csv` path.

#### [MODIFY] [__init__.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/imu/__init__.py)
- Export `resolve_imu_path`, `count_imu_records`, and `iter_imu_records`.

#### [MODIFY] [processor.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/imu/processor.py)
- Update `ImuSessionProcessor.process_stream(imu_path, gnss_csv_path=None)` to iterate via `iter_imu_records(imu_path)`, supporting both `.bin` and `.csv` transparently.

#### [MODIFY] [convert_session_to_mcap.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/convert_session_to_mcap.py)
- Replace `imu_csv` lookup with `imu_path, is_imu_bin = resolve_imu_path(session_dir)`.
- Use `count_imu_records(imu_path)` for $O(1)$ progress total and stream via `parse_imu_records` / `ImuSessionProcessor.process_stream(imu_path, ...)`.

#### [MODIFY] [imu_aligner.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/CAN_Processing/imu_aligner.py)
- Update `load_phone_imu_yaw()` to resolve `imu/imu_frames.bin` (with `.csv` fallback) via `resolve_imu_path` + `iter_imu_records`.

#### [MODIFY] [session_reader.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_characterization/session_reader.py)
- Update `_attach_imu_and_gnss()` (used by custom tracker characterization & replay) to load IMU gyro/yaw via `resolve_imu_path` + `iter_imu_records`.

#### [MODIFY] [sync_and_process_sessions.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/sync_and_process_sessions.py)
- Update `has_other_streams` check (`resolve_imu_path(session_dir)[0] is not None`) so non-radar IMU-only `.bin` sessions are still exported to MCAP.

#### [MODIFY] Diagnostic Scripts (`scripts/`)
- [session_health_check.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/scripts/session_health_check.py): Read `imu_frames.bin` or `imu_frames.csv` via `resolve_imu_path` + `iter_imu_records`.
- [verify_raw_data_parity.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/scripts/verify_raw_data_parity.py): Verify `.bin` (or `.csv` fallback) monotonicity, duplicates, and cadence.
- [cross_sensor_sync_engine.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/scripts/cross_sensor_sync_engine.py): Read `.bin` (or `.csv` fallback) for high-rate IMU stream audit & plots.

---

### 3. Tests

#### Android JVM Unit Tests
- [ImuRingBufferTest.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/recording/ImuRingBufferTest.kt): Verify binary 68-byte little-endian encoding, batch drain count, and ring wrap-around.
- [ImuSessionRecorderTest.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/recording/ImuSessionRecorderTest.kt): Verify `imu/imu_frames.bin` creation, 16-byte `RIMM` v1 header, exact byte size `16 + N * 68`, and decoded field round-trip.
- [SessionSyncAuditorTest.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/recording/SessionSyncAuditorTest.kt): Add test verifying `SessionSyncAuditor` audits `imu_frames.bin` (while retaining existing `imu_frames.csv` legacy fallback tests).
- [SessionWriterDrainTest.kt](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/test/java/com/bajajauto/roadsense/recording/SessionWriterDrainTest.kt): Update `relativePath` string if referencing `imu_frames.csv`.

#### Python Unit Tests
- [test_imu_module.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/scripts/tests/test_imu_module.py): Add `.bin` `RIMM` round-trip test, truncated-tail crash tolerance test, and `.csv` fallback test.
- [test_imu_aligner.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/CAN_Processing/tests/test_imu_aligner.py): Verify `load_phone_imu_yaw()` reads `.bin` as well as `.csv`.

---

## Verification Plan

### Automated Tests
1. **Android JVM Suite:**
   ```powershell
   $env:JAVA_HOME = "C:\Users\rakadu1.AHEAD\Android_Studio\android-studio-quail4-windows\android-studio\jbr"
   ./gradlew testDebugUnitTest --console=plain
   ```
2. **Python IMU & CAN Alignment Tests:**
   ```powershell
   conda run -n roadsense-mcap pytest scripts/tests/test_imu_module.py tools/CAN_Processing/tests/test_imu_aligner.py -v
   ```
3. **MCAP Regression Check on Existing Session (`.csv` fallback) + Synthetic `.bin` Session:**
   - Verify `convert_session_to_mcap.py` produces identical `/imu/data`, `/imu/vehicle`, and `/imu/pose` message counts and values when converting a `.csv` session vs. the same records encoded as `.bin`.

### Manual Verification (On-Device)
- Record a short session on the phone, inspect `imu/imu_frames.bin` size (`16 + frames * 68`), confirm `SessionSyncAuditor` reports green IMU sync health, and pull & convert the session to `.mcap` on PC.
