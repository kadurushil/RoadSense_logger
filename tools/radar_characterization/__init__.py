"""
RoadSense AWR1843BOOST Point-Cloud Characterization Toolkit (Plan #131, Phase 1).

Provides automated PC analysis of raw TI AWR1843BOOST radar point clouds (TLV 1..7)
paired with synchronized Vision tracks, 200 Hz IMU, GNSS, and VCU CAN inputs to produce
an empirical Radar Behavior Report and version-locked `radar_sensor_profile.json`.
"""

from .projection import CameraCalib, project_radar_points_to_image, compute_reliable_camera_fov_mask
from .session_reader import (
    RadarFrameRecord,
    VisionTrackRecord,
    VisionFrameRecord,
    AlignedSession,
    discover_sessions_and_vision,
    load_raw_session,
    load_vision_mcap,
)

__all__ = [
    "CameraCalib",
    "project_radar_points_to_image",
    "compute_reliable_camera_fov_mask",
    "RadarFrameRecord",
    "VisionTrackRecord",
    "VisionFrameRecord",
    "AlignedSession",
    "discover_sessions_and_vision",
    "load_raw_session",
    "load_vision_mcap",
]
