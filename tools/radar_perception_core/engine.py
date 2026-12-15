"""
Top-level Standalone Dual-Path Radar Perception Engine Facade (Plan #132, Phase 2).

Orchestrates Stages 0 -> 1 -> 2A (Static Occupancy Grid + Static Objects) -> 2B (GTRACK Dynamic Tracker)
with zero UI/Android/Foxglove coupling.
"""

from __future__ import annotations

import time
from typing import Optional

import numpy as np

from .ego_motion import EgoMotionEstimator
from .gtrack_dynamic_tracker import GtrackDynamicTracker
from .occupancy_grid import StaticOccupancyGrid
from .physics_preprocessor import PointPhysicsPreprocessor
from .profile import RadarSensorProfile
from .data_models import EgoHint, PerceptionFrameResult


class RadarPerceptionEngine:
    """
    Standalone real-time radar perception engine operating strictly on raw TLV 1 point clouds
    with optional tiered ego-motion assist (CAN TLV 5 -> Phone 200 Hz IMU -> Pure Radar RANSAC).
    """

    def __init__(self, profile: Optional[RadarSensorProfile] = None) -> None:
        self.profile = profile or RadarSensorProfile.load_default()
        self.ego_estimator = EgoMotionEstimator(self.profile)
        self.preprocessor = PointPhysicsPreprocessor(self.profile)
        self.occupancy_grid = StaticOccupancyGrid(self.profile)
        self.dynamic_tracker = GtrackDynamicTracker(self.profile)

    def reset(self) -> None:
        self.ego_estimator.reset()
        self.occupancy_grid.reset()
        self.dynamic_tracker.reset()

    def process_frame(
        self,
        xr: np.ndarray,
        yr: np.ndarray,
        zr: np.ndarray,
        vr: np.ndarray,
        snr_db: np.ndarray,
        dt_s: float = 0.05,
        ego_hint: Optional[EgoHint] = None,
        frame_number: int = 0,
        mono_ns: int = 0,
        build_grid_snapshot: bool = True,
    ) -> PerceptionFrameResult:
        """
        Processes a single 20 Hz radar point cloud frame.

        Inputs (all 1D arrays of length N in canonical Radar ISO frame):
          xr     : Lateral (+right, meters)
          yr     : Longitudinal (+forward, meters)
          zr     : Elevation (+up, meters)
          vr     : Radial Doppler velocity (m/s)
          snr_db : True Range CFAR SNR (dB)
        """
        t0 = time.perf_counter()

        # Stage 0: Tiered Ego-Motion & Grade-Safe ZUPT Standstill Lock
        ego = self.ego_estimator.update(xr, yr, vr, dt_s=dt_s, ego_hint=ego_hint)

        # Normalize TI DSP elevation axis (dss_data_path.c outputs -sin(el) inverted Z)
        zr_up = (self.profile.z_sign * zr).astype(np.float32, copy=False) if self.profile.z_sign != 1.0 else zr

        # Stage 1: Physics Preprocessor & Non-Destructive Geometric Multipath Tagger
        static_prior = self.occupancy_grid.get_mature_static_mask()
        annotations = self.preprocessor.process(
            xr=xr,
            yr=yr,
            zr=zr_up,
            vr=vr,
            snr_db=snr_db,
            ego=ego,
            left_guardrail_x=self.occupancy_grid.left_guardrail_x,
            right_guardrail_x=self.occupancy_grid.right_guardrail_x,
            static_occ_prior=static_prior,
            grid_x_min=self.occupancy_grid.X_MIN,
            grid_y_min=self.occupancy_grid.Y_MIN,
            grid_cell_size=self.occupancy_grid.CELL_SIZE,
        )

        # Stage 2A: Ego-Compensated 2D Static Occupancy Grid + World-Anchored Static Objects
        static_tracks, grid_snap, promotions = self.occupancy_grid.update(
            xr=xr,
            yr=yr,
            zr=zr_up,
            annotations=annotations,
            ego=ego,
            dt_s=dt_s,
            build_snapshot=build_grid_snapshot,
        )

        # Stage 2B: GTRACK Point-to-Track Allocation + 2-Model IMM-EKF + Polar 2D DBSCAN
        dynamic_tracks = self.dynamic_tracker.update(
            xr=xr,
            yr=yr,
            vr=vr,
            snr_db=snr_db,
            annotations=annotations,
            ego=ego,
            dt_s=dt_s,
            static_promotions=promotions,
        )

        all_tracks = dynamic_tracks + static_tracks
        proc_ms = (time.perf_counter() - t0) * 1000.0

        return PerceptionFrameResult(
            frame_number=frame_number,
            mono_ns=mono_ns,
            ego_state=ego,
            point_annotations=annotations,
            tracks=all_tracks,
            occupancy_grid=grid_snap,
            proc_time_ms=proc_ms,
        )
