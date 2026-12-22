"""
RoadSense Unified IMU Reader (`RIMM` v1 binary + legacy CSV fallback)
=====================================================================
Provides a single zero-duplication reader used across all RoadSense PC tooling:
  - `tools/imu/processor.py` -> `tools/convert_session_to_mcap.py`
  - `tools/CAN_Processing/imu_aligner.py`
  - `tools/radar_characterization/session_reader.py`
  - `tools/sync_and_process_sessions.py`
  - `scripts/session_health_check.py`, `scripts/verify_raw_data_parity.py`,
    `scripts/cross_sensor_sync_engine.py`

Binary Format (`imu/imu_frames.bin`, `RIMM` v1, little-endian):
  - 16-byte header (`<4sHHII`):
      magic = b"RIMM", version = 1, record_size = 68, flags = 0, reserved = 0
  - Fixed 68-byte records (`<qq13f`):
      elapsed_realtime_ns (int64), wall_time_ms (int64),
      ax, ay, az, gx, gy, gz, qx, qy, qz, qw, lin_ax, lin_ay, lin_az (13 x float32)

Any partial trailing record (< 68 bytes) left by an unclean power-off is silently ignored.
Legacy `imu/imu_frames.csv` files are transparently supported as fallback.
"""

from __future__ import annotations

import csv
import os
import struct
from typing import Generator, Optional, Tuple

IMU_MAGIC = b"RIMM"
IMU_VERSION = 1
IMU_HEADER_SIZE = 16
IMU_RECORD_SIZE = 68
IMU_HEADER_STRUCT = struct.Struct("<4sHHII")
IMU_RECORD_STRUCT = struct.Struct("<qq13f")

IMU_BIN_FILENAME = "imu_frames.bin"
IMU_CSV_FILENAME = "imu_frames.csv"

_READ_CHUNK_RECORDS = 960  # 960 * 68 = 65,280 bytes aligned chunk reads
_READ_CHUNK_BYTES = _READ_CHUNK_RECORDS * IMU_RECORD_SIZE

ImuRecord = Tuple[
    int,            # elapsed_realtime_ns
    Optional[int],  # wall_time_ms
    float, float, float,  # ax, ay, az
    float, float, float,  # gx, gy, gz
    float, float, float, float,  # qx, qy, qz, qw
    float, float, float,  # lin_ax, lin_ay, lin_az
]


def is_binary_imu_file(imu_path: str) -> bool:
    """Returns True if [imu_path] starts with the `RIMM` binary header magic."""
    if not os.path.isfile(imu_path):
        return False
    try:
        with open(imu_path, "rb") as f:
            magic = f.read(4)
        return magic == IMU_MAGIC
    except OSError:
        return False


def resolve_imu_path(session_dir: str) -> Tuple[Optional[str], bool]:
    """
    Locates the IMU recording file inside [session_dir], preferring binary `.bin`
    and falling back to legacy `.csv`. Returns `(path, is_binary)` or `(None, False)`.
    """
    candidates = (
        (os.path.join(session_dir, "imu", IMU_BIN_FILENAME), True),
        (os.path.join(session_dir, IMU_BIN_FILENAME), True),
        (os.path.join(session_dir, "imu", IMU_CSV_FILENAME), False),
        (os.path.join(session_dir, IMU_CSV_FILENAME), False),
    )
    for path, expect_bin in candidates:
        if os.path.isfile(path):
            if expect_bin:
                if is_binary_imu_file(path):
                    return path, True
                continue
            return path, False
    return None, False


def count_imu_records(imu_path: str) -> int:
    """
    Returns total IMU record count:
      - O(1) file-size calculation for valid `RIMM` v1 binary files.
      - Fast newline count (minus header) for legacy `.csv` files.
    """
    if not imu_path or not os.path.isfile(imu_path):
        return 0
    try:
        file_size = os.path.getsize(imu_path)
        if is_binary_imu_file(imu_path):
            if file_size < IMU_HEADER_SIZE:
                return 0
            with open(imu_path, "rb") as f:
                header = f.read(IMU_HEADER_SIZE)
            magic, version, rec_size, _flags, _reserved = IMU_HEADER_STRUCT.unpack(header)
            if magic != IMU_MAGIC or version != IMU_VERSION or rec_size != IMU_RECORD_SIZE:
                return 0
            return (file_size - IMU_HEADER_SIZE) // rec_size

        newlines = 0
        with open(imu_path, "rb") as f:
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                newlines += chunk.count(b"\n")
        return max(0, newlines - 1)
    except (OSError, struct.error):
        return 0


def iter_imu_records(imu_path: str) -> Generator[ImuRecord, None, None]:
    """
    Yields `(mono_ns, wall_ms, ax, ay, az, gx, gy, gz, qx, qy, qz, qw, lin_ax, lin_ay, lin_az)`
    tuples from either a `RIMM` v1 `.bin` file or a legacy `.csv` file.
    """
    if not imu_path or not os.path.isfile(imu_path):
        return

    if is_binary_imu_file(imu_path):
        with open(imu_path, "rb") as f:
            header = f.read(IMU_HEADER_SIZE)
            if len(header) < IMU_HEADER_SIZE:
                return
            magic, version, rec_size, _flags, _reserved = IMU_HEADER_STRUCT.unpack(header)
            if magic != IMU_MAGIC or version != IMU_VERSION or rec_size != IMU_RECORD_SIZE:
                raise ValueError(
                    f"Unsupported IMU binary header in {imu_path}: "
                    f"magic={magic!r}, version={version}, record_size={rec_size}"
                )

            unpack_iter = IMU_RECORD_STRUCT.iter_unpack
            remainder = b""
            while True:
                chunk = f.read(_READ_CHUNK_BYTES)
                if not chunk:
                    break
                buf = (remainder + chunk) if remainder else chunk
                usable = (len(buf) // IMU_RECORD_SIZE) * IMU_RECORD_SIZE
                if usable > 0:
                    yield from unpack_iter(memoryview(buf)[:usable])
                remainder = buf[usable:]
            # Intentionally discard any truncated trailing bytes (< IMU_RECORD_SIZE)
        return

    with open(imu_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                mono_ns = int(row["elapsed_realtime_ns"])
                raw_wall = row.get("wall_time_ms")
                wall_ms = int(raw_wall) if raw_wall else None
                yield (
                    mono_ns,
                    wall_ms,
                    float(row["ax"]),
                    float(row["ay"]),
                    float(row["az"]),
                    float(row["gx"]),
                    float(row["gy"]),
                    float(row["gz"]),
                    float(row["qx"]),
                    float(row["qy"]),
                    float(row["qz"]),
                    float(row["qw"]),
                    float(row.get("lin_ax") or 0.0),
                    float(row.get("lin_ay") or 0.0),
                    float(row.get("lin_az") or 0.0),
                )
            except (ValueError, KeyError, TypeError):
                continue
