"""
RoadSense IMU Processing Package
================================
Modular processing, 6-DOF spatial transformation, and GNSS-IMU course fusion.

Exports:
  - ImuFrameTransformer: 3D mounting extrinsics and coordinate rotations.
  - GnssImuHeadingFilter: 2-state EKF with ZUPT and GPS Doppler course fusion.
  - ImuSessionProcessor: Stream processor yielding synchronized raw and vehicle samples.
"""

from .transforms import ImuFrameTransformer
from .heading_filter import GnssImuHeadingFilter, wrap_pi, wrap_360
from .processor import ImuSessionProcessor
from .reader import (
    IMU_MAGIC,
    IMU_VERSION,
    IMU_HEADER_SIZE,
    IMU_RECORD_SIZE,
    IMU_HEADER_STRUCT,
    IMU_RECORD_STRUCT,
    is_binary_imu_file,
    resolve_imu_path,
    count_imu_records,
    iter_imu_records,
)

__all__ = [
    "ImuFrameTransformer",
    "GnssImuHeadingFilter",
    "ImuSessionProcessor",
    "wrap_pi",
    "wrap_360",
    "IMU_MAGIC",
    "IMU_VERSION",
    "IMU_HEADER_SIZE",
    "IMU_RECORD_SIZE",
    "IMU_HEADER_STRUCT",
    "IMU_RECORD_STRUCT",
    "is_binary_imu_file",
    "resolve_imu_path",
    "count_imu_records",
    "iter_imu_records",
]

