"""
Top-level Standalone Dual-Path Radar Perception Engine Facade (Plan #132, Phase 2).

Orchestrates Stages 0 -> 1 -> 2A (Static Occupancy Grid + Static Objects) -> 2B (GTRACK Dynamic Tracker)
with zero UI/Android/Foxglove coupling.
"""

from __future__ import annotations

import math
import time
from typing import List, Optional, Tuple

import numpy as np

from .ego_motion import EgoMotionEstimator
from .gtrack_dynamic_tracker import GtrackDynamicTracker
from .occupancy_grid import StaticOccupancyGrid
from .physics_preprocessor import PointPhysicsPreprocessor
from .profile import RadarSensorProfile
from .track_promoter import TrackPromotionGate
from .data_models import EgoHint, PerceptionFrameResult, TRACK_STATE_CONFIRMED, TrackOutput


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
        self.track_promoter = TrackPromotionGate(self.profile)
        self._prev_dyn_tracks: List[TrackOutput] = []

    def reset(self) -> None:
        self.ego_estimator.reset()
        self.occupancy_grid.reset()
        self.dynamic_tracker.reset()
        self.track_promoter.reset()
        self._prev_dyn_tracks.clear()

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
        zone_prior = self.occupancy_grid.get_warped_zone_grid(ego)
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
            zone_grid_prior=zone_prior,
            grid_x_min=self.occupancy_grid.X_MIN,
            grid_y_min=self.occupancy_grid.Y_MIN,
            grid_cell_size=self.occupancy_grid.CELL_SIZE,
        )

        # Build predicted moving D* OBB footprints from previous frame for Dynamic-First DOGMa carve-out
        # Only genuinely moving tracks (wspd >= 1.50, or compact VRU >= 0.90) carve DOGMa so stationary
        # cars/walls are never eroded by jittery low-speed tracks.
        dt_clamped = float(np.clip(dt_s, 0.005, 0.25))
        dyn_footprints: List[Tuple[float, float, float, float, float]] = []
        for d in self._prev_dyn_tracks:
            if d.is_confirmed_or_coasted and d.hits >= 4:
                wspd = math.hypot(d.vx + ego.vx_right_mps, d.vy + ego.vy_fwd_mps)
                min_w = 0.65 if (d.class_hint == "VRU" and d.major_size < 1.8) else 1.50
                if wspd >= min_w:
                    dyn_footprints.append((
                        d.x + d.vx * dt_clamped,
                        d.y + d.vy * dt_clamped,
                        d.major_size,
                        d.minor_size,
                        d.orientation_deg,
                    ))

        # Stage 2A: Ego-Compensated 2D Static Occupancy Grid + Structural Road Corridor
        static_tracks, grid_snap, promotions, road_corridor = self.occupancy_grid.update(
            xr=xr,
            yr=yr,
            zr=zr_up,
            annotations=annotations,
            ego=ego,
            dt_s=dt_s,
            build_snapshot=build_grid_snapshot,
            dynamic_footprints=dyn_footprints,
        )

        # Stage 2B: GTRACK Point-to-Track Allocation + 2-Model IMM-EKF + Polar 2D DBSCAN + DOGMa Static Veto
        dynamic_tracks = self.dynamic_tracker.update(
            xr=xr,
            yr=yr,
            vr=vr,
            snr_db=snr_db,
            annotations=annotations,
            ego=ego,
            dt_s=dt_s,
            static_promotions=promotions,
            road_corridor=road_corridor,
            static_tracks=static_tracks,
            occ_log_odds=self.occupancy_grid.log_odds,
            occ_hits=self.occupancy_grid.hits,
            occ_cell_class=self.occupancy_grid.cell_class,
        )
        self._prev_dyn_tracks = dynamic_tracks

        # Part A Full Oriented-Box (OBB) Cross-Path Mutual Exclusion:
        # Suppress any S* static track OR ROAD_OBJECT/HARD_GUARD structure overlapping a confirmed/coasted
        # genuinely moving D* track's full oriented footprint.
        active_dyn = []
        for d in dynamic_tracks:
            if d.is_confirmed_or_coasted and d.hits >= 4:
                wspd = math.hypot(d.vx + ego.vx_right_mps, d.vy + ego.vy_fwd_mps)
                min_w = 0.65 if (d.class_hint == "VRU" and d.major_size < 1.8) else 1.50
                if wspd >= min_w:
                    active_dyn.append(d)

        def _overlaps_dyn_obb(px: float, py: float, extra_pad: float) -> bool:
            for d in active_dyn:
                hdg = math.radians(d.orientation_deg)
                ux_h, uy_h = math.sin(hdg), math.cos(hdg)
                dx = px - d.x
                dy = py - d.y
                hl = 0.5 * max(d.major_size, 1.4) + extra_pad
                hw = 0.5 * max(d.minor_size, 1.0) + extra_pad
                if abs(dx * ux_h + dy * uy_h) <= hl and abs(dx * uy_h - dy * ux_h) <= hw:
                    return True
            return False

        if active_dyn:
            if static_tracks:
                static_tracks = [
                    st
                    for st in static_tracks
                    if not _overlaps_dyn_obb(st.x, st.y, 0.65 + 0.5 * min(st.minor_size, 2.0))
                ]
            if road_corridor is not None and road_corridor.detected_structures:
                road_corridor.detected_structures = [
                    s
                    for s in road_corridor.detected_structures
                    if s.label not in ("ROAD_OBJECT", "HARD_GUARD") or not _overlaps_dyn_obb(s.cx_m, s.cy_m, 0.65)
                ]

        if self.profile.enable_semantic_promotion:
            all_tracks = self.track_promoter.apply(
                dynamic_tracks=dynamic_tracks,
                static_tracks=static_tracks,
                road_corridor=road_corridor,
                zr_up=zr_up,
                annotations=annotations,
                ego=ego,
            )
        else:
            all_tracks = dynamic_tracks + static_tracks

        # Stage 2C: Refine 20 Hz Drivable Free-Space Corridor Length & Shoulder Carving
        if road_corridor is not None:
            self.occupancy_grid.structure_analyzer.compute_drivable_freespace(
                corridor=road_corridor,
                tracks=all_tracks,
                log_odds=self.occupancy_grid.log_odds,
                hits=self.occupancy_grid.hits,
                cell_class=self.occupancy_grid.cell_class,
                xr=xr,
                yr=yr,
                ego=ego,
            )

        proc_ms = (time.perf_counter() - t0) * 1000.0

        return PerceptionFrameResult(
            frame_number=frame_number,
            mono_ns=mono_ns,
            ego_state=ego,
            point_annotations=annotations,
            tracks=all_tracks,
            occupancy_grid=grid_snap,
            road_corridor=road_corridor,
            proc_time_ms=proc_ms,
        )
