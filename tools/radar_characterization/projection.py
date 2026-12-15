"""
Exact vectorized NumPy port of RoadSense's SpatialProjectionEngine.kt camera projection model.

Coordinate Conventions (Single-Source Contract, Plan #130/#131):
  - Radar ISO Frame:
      +x_radar : Right lateral offset (meters)
      +y_radar : Forward longitudinal range (meters)
      +z_radar : Upward elevation relative to radar horizontal plane (meters)
  - Camera Extrinsics (from radar_camera_calib.json):
      pitchDeg  : Downward camera pitch (+ = nose down toward asphalt)
      yawDeg    : Camera yaw (+ = right / clockwise)
      rollDeg   : Optical roll (+ = clockwise)
      setbackM  : Camera longitudinal setback behind radar (+ = camera behind radar)
      heightOffsetM : Camera height above radar plane (+ = camera above radar)
      radarHeightM  : Radar height above ground asphalt (+ = above ground)
  - Image Pixel Frame:
      u_px in [0, width)  left -> right
      v_px in [0, height) top -> bottom
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import numpy as np


@dataclass(frozen=True)
class CameraCalib:
    """Pinhole intrinsics + 6-DOF radar-to-camera extrinsics matching CalibrationParameters.kt."""

    lateral_offset_m: float = 0.0
    setback_m: float = 0.30
    height_offset_m: float = 0.50
    radar_height_m: float = 0.95
    pitch_deg: float = 7.0
    yaw_deg: float = 0.0
    roll_deg: float = 0.0
    nudge_pitch_deg: float = 0.0
    nudge_yaw_deg: float = 0.0
    radar_yaw_offset_deg: float = 0.0
    width: int = 1280
    height: int = 720
    fx: float = 909.54
    fy: float = 909.54
    cx: float = 640.0
    cy: float = 360.0
    hfov_deg: float = 70.0
    vfov_deg: float = 43.0

    @property
    def effective_pitch_deg(self) -> float:
        return self.pitch_deg + self.nudge_pitch_deg

    @property
    def effective_yaw_deg(self) -> float:
        return self.yaw_deg + self.nudge_yaw_deg

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CameraCalib":
        width = int(data.get("streamWidth", data.get("image_width", 1280)))
        height = int(data.get("streamHeight", data.get("image_height", 720)))
        fx = float(data.get("fx", 909.54))
        fy = float(data.get("fy", fx))
        cx = float(data.get("cx", width * 0.5))
        cy = float(data.get("cy", height * 0.5))
        hfov = float(data.get("hfovDeg", math.degrees(2.0 * math.atan(width / (2.0 * max(fx, 1.0))))))
        vfov = float(data.get("vfovDeg", math.degrees(2.0 * math.atan(height / (2.0 * max(fy, 1.0))))))
        return cls(
            lateral_offset_m=float(data.get("lateralOffsetM", 0.0)),
            setback_m=float(data.get("setbackM", 0.30)),
            height_offset_m=float(data.get("heightOffsetM", 0.50)),
            radar_height_m=float(data.get("radarHeightM", 0.95)),
            pitch_deg=float(data.get("pitchDeg", data.get("pitch_deg", 7.0))),
            yaw_deg=float(data.get("yawDeg", data.get("yaw_deg", 0.0))),
            roll_deg=float(data.get("rollDeg", data.get("roll_deg", 0.0))),
            nudge_pitch_deg=float(data.get("nudgePitchDeg", 0.0)),
            nudge_yaw_deg=float(data.get("nudgeYawDeg", 0.0)),
            radar_yaw_offset_deg=float(data.get("radarYawOffsetDeg", 0.0)),
            width=width,
            height=height,
            fx=fx,
            fy=fy,
            cx=cx,
            cy=cy,
            hfov_deg=hfov,
            vfov_deg=vfov,
        )

    @classmethod
    def from_calib_json(cls, path: str) -> "CameraCalib":
        with open(path, "r", encoding="utf-8") as f:
            return cls.from_dict(json.load(f))

    @classmethod
    def from_vision_json_header(cls, header: Dict[str, Any], fallback: Optional["CameraCalib"] = None) -> "CameraCalib":
        """Constructs calibration from a `*_vision_tracks.json` root header (merging fallback mount offsets)."""
        ext = header.get("camera_extrinsics", {})
        base = fallback or cls()
        cam_height = float(ext.get("height_m", base.radar_height_m + base.height_offset_m))
        radar_h = base.radar_height_m
        h_off = max(0.0, cam_height - radar_h)
        width = int(header.get("image_width", base.width))
        height = int(header.get("image_height", base.height))
        fx = float(ext.get("fx", base.fx))
        fy = float(ext.get("fy", base.fy))
        cx = float(ext.get("cx", width * 0.5))
        cy = float(ext.get("cy", height * 0.5))
        hfov = math.degrees(2.0 * math.atan(width / (2.0 * max(fx, 1.0))))
        vfov = math.degrees(2.0 * math.atan(height / (2.0 * max(fy, 1.0))))
        return cls(
            lateral_offset_m=base.lateral_offset_m,
            setback_m=base.setback_m,
            height_offset_m=h_off,
            radar_height_m=radar_h,
            pitch_deg=float(ext.get("pitch_deg", base.effective_pitch_deg)),
            yaw_deg=float(ext.get("yaw_deg", base.effective_yaw_deg)),
            roll_deg=float(ext.get("roll_deg", base.roll_deg)),
            nudge_pitch_deg=0.0,
            nudge_yaw_deg=0.0,
            radar_yaw_offset_deg=base.radar_yaw_offset_deg,
            width=width,
            height=height,
            fx=fx,
            fy=fy,
            cx=cx,
            cy=cy,
            hfov_deg=hfov,
            vfov_deg=vfov,
        )


def _rotation_matrix(calib: CameraCalib) -> Tuple[float, ...]:
    """Computes R = R_roll * R_pitch * R_yaw matching SpatialProjectionEngine.kt lines 63-85."""
    pitch_rad = math.radians(calib.effective_pitch_deg)
    yaw_rad = math.radians(calib.effective_yaw_deg)
    roll_rad = math.radians(calib.roll_deg)

    cos_y, sin_y = math.cos(yaw_rad), math.sin(yaw_rad)
    cos_p, sin_p = math.cos(pitch_rad), math.sin(pitch_rad)
    cos_r, sin_r = math.cos(roll_rad), math.sin(roll_rad)

    r00 = cos_y * cos_r - sin_y * sin_p * sin_r
    r01 = cos_p * sin_r
    r02 = -sin_y * cos_r - cos_y * sin_p * sin_r

    r10 = -cos_y * sin_r - sin_y * sin_p * cos_r
    r11 = cos_p * cos_r
    r12 = sin_y * sin_r - cos_y * sin_p * cos_r

    r20 = sin_y * cos_p
    r21 = sin_p
    r22 = cos_y * cos_p
    return r00, r01, r02, r10, r11, r12, r20, r21, r22


def project_radar_points_to_image(
    x_radar: np.ndarray,
    y_radar: np.ndarray,
    target_height_m: float,
    calib: CameraCalib,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """
    Projects radar points (x_right, y_fwd) at an assumed target height above the radar plane
    into camera image pixel coordinates (u_px, v_px), matching SpatialProjectionEngine.kt 1:1.

    Args:
        x_radar: 1D array of radar lateral offsets (+right, meters).
        y_radar: 1D array of radar longitudinal ranges (+forward, meters).
        target_height_m: Elevation relative to radar plane (e.g. -calib.radar_height_m for ground,
                         0.0 for radar plane / mid-bumper height).
        calib: CameraCalib extrinsics & pinhole intrinsics.

    Returns:
        (u_px, v_px, depth_m, valid_mask) all float64/bool 1D arrays of shape (N,).
    """
    x_r = np.asarray(x_radar, dtype=np.float64)
    y_r = np.asarray(y_radar, dtype=np.float64)
    n = x_r.shape[0]
    if n == 0:
        empty_f = np.empty(0, dtype=np.float64)
        empty_b = np.empty(0, dtype=bool)
        return empty_f, empty_f, empty_f, empty_b

    r00, r01, r02, r10, r11, r12, r20, r21, r22 = _rotation_matrix(calib)

    x0 = x_r - calib.lateral_offset_m
    z0 = y_r - calib.setback_m
    y0 = -(float(target_height_m) - calib.height_offset_m)

    z_cam = r20 * x0 + r21 * y0 + r22 * z0
    valid = (y_r > 0.2) & (z0 > 0.1) & (z_cam > 0.1)

    safe_z = np.where(valid, z_cam, 1.0)
    x_cam = r00 * x0 + r01 * y0 + r02 * z0
    y_cam = r10 * x0 + r11 * y0 + r12 * z0

    u_px = np.where(valid, calib.fx * (x_cam / safe_z) + calib.cx, np.nan)
    v_px = np.where(valid, calib.fy * (y_cam / safe_z) + calib.cy, np.nan)
    depth_m = np.where(valid, z_cam, np.nan)
    return u_px, v_px, depth_m, valid


def compute_reliable_camera_fov_mask(
    x_radar: np.ndarray,
    y_radar: np.ndarray,
    calib: CameraCalib,
    min_y_m: float = 3.0,
    max_y_m: float = 75.0,
    edge_margin_deg: float = 4.0,
) -> np.ndarray:
    """
    Returns boolean mask for radar points that lie strictly inside the camera's reliable
    horizontal field of view (so peripheral radar points outside the camera frustum are
    tagged OUT_OF_CAM_FOV / IGNORE rather than false clutter).
    """
    x_r = np.asarray(x_radar, dtype=np.float64)
    y_r = np.asarray(y_radar, dtype=np.float64)
    if x_r.size == 0:
        return np.empty(0, dtype=bool)

    az_deg = np.degrees(np.arctan2(x_r, np.maximum(y_r, 1e-3))) - calib.effective_yaw_deg
    half_hfov = max(5.0, calib.hfov_deg * 0.5 - edge_margin_deg)
    return (y_r >= min_y_m) & (y_r <= max_y_m) & (np.abs(az_deg) <= half_hfov)
