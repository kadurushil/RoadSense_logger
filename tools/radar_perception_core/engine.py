"""
========================================================================================
Top-Level Radar Perception Engine Facade (`engine.py`)
========================================================================================

WHAT THIS FILE DOES:
  Orchestrates the complete 20 Hz Dual-Path Radar Perception Pipeline on raw TLV 1
  point clouds with zero UI, Android, or Foxglove coupling:
    Stage 0  (`ego/`)      -> Tiered Ego-Motion + Grade-Safe ZUPT Standstill Lock
    Stage 1  (`physics/`)  -> Physics Preprocessor + 6-Detector Multipath Tagger
    Stage 2A (`grid/`)     -> Ego-Compensated 2D DOGMa Occupancy Grid + Static S* Tracker
    Stage 2B (`tracking/`) -> Polar Mahalanobis GTRACK + 6D IMM-EKF + Polar DBSCAN
    Stage 2D (`scene/`)    -> Semantic Track Promotion & ADAS Relevance Gate
    Stage 2C (`scene/`)    -> Obstacle-Carved 20 Hz Drivable Free-Space Corridor

HOW IT WORKS:
  - `RadarPerceptionEngine(profile=None, tuning=None)` initializes all stage engines
    from `profile.py` and `tuning.py` (`DEFAULT_TUNING`).
  - `process_frame(...)` runs Stages 0 -> 1 -> 2A -> 2B -> Cross-Path OBB Mutual
    Exclusion -> 2D -> 2C and returns an immutable `PerceptionFrameResult`.

HOW THIS DIFFERS FROM / EXCELS OVER THE OLD ONBOARD TI TLV3 TRACKER:
  - Old TI TLV3 tracker: single-path point-cloud-only tracker with no static occupancy
    memory, no ego-motion standstill lock, 3D DBSCAN shatter, and raw unlabelled boxes.
  - Custom Dual-Path Engine: separates Dynamic (D1..9999) and Static (S10001+) worlds
    with Dynamic-First OBB carve-out, zero-overlap mutual exclusion, and ADAS-ready
    semantic classification (`VEHICLE`, `VRU`, `PARKED_VEHICLE`, `POLE`, `WALL_BARRIER`).

C++ MIRROR: `app/src/main/cpp/radar_perception_core/src/engine.cpp`
TUNING:     `tuning.py -> TrackerTuning` (specifically `EngineArbitrationTuning`)
========================================================================================
"""

from __future__ import annotations

import math
import time
from typing import List, Optional, Tuple

import numpy as np

from .data_models import EgoHint, PerceptionFrameResult, TrackOutput
from .ego import EgoMotionEstimator
from .grid import StaticOccupancyGrid
from .physics import PointPhysicsPreprocessor
from .profile import RadarSensorProfile, SceneStructureProfile
from .scene import TrackPromotionGate, obb_overlaps
from .scene.track_classifier import StageBTrackClassifier
from .tracking import GtrackDynamicTracker
from .tuning import DEFAULT_TUNING, TrackerTuning


class RadarPerceptionEngine:
    """
    Standalone real-time radar perception engine operating strictly on raw TLV 1 point clouds
    with optional tiered ego-motion assist (CAN TLV 5 -> Phone 200 Hz IMU -> Pure Radar RANSAC).
    """

    def __init__(
        self,
        profile: Optional[RadarSensorProfile] = None,
        tuning: Optional[TrackerTuning] = None,
    ) -> None:
        self.tuning = tuning or DEFAULT_TUNING
        if profile is not None:
            self.profile = profile
        elif self.tuning.use_json_profiles:
            self.profile = RadarSensorProfile.load_default()
        else:
            self.profile = RadarSensorProfile()

        scene_profile = SceneStructureProfile.load_default() if self.tuning.use_json_profiles else SceneStructureProfile()

        self.ego_estimator = EgoMotionEstimator(self.profile, tuning=self.tuning.ego)
        self.preprocessor = PointPhysicsPreprocessor(self.profile, tuning=self.tuning.physics)
        self.occupancy_grid = StaticOccupancyGrid(
            self.profile,
            tuning=self.tuning.grid,
            scene_tuning=self.tuning.scene,
            scene_profile=scene_profile,
        )
        self.dynamic_tracker = GtrackDynamicTracker(
            self.profile,
            tuning=self.tuning.gtrack,
            imm_tuning=self.tuning.imm,
            dbscan_tuning=self.tuning.dbscan,
        )
        self.track_promoter = TrackPromotionGate(self.profile, tuning=self.tuning.promoter)
        self.stage_b_classifier = StageBTrackClassifier(
            model_path=self.tuning.stage_b_model_path or None,
            mode=self.tuning.stage_b_mode,
        )
        self._prev_dyn_tracks: List[TrackOutput] = []

    def reset(self) -> None:
        self.ego_estimator.reset()
        self.occupancy_grid.reset()
        self.dynamic_tracker.reset()
        self.track_promoter.reset()
        self.stage_b_classifier.reset()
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
        arb = self.tuning.arbitration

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

        # Predicted moving D* OBB footprints from previous frame for Dynamic-First DOGMa carve-out
        dt_clamped = float(np.clip(dt_s, 0.005, 0.25))
        dyn_footprints: List[Tuple[float, float, float, float, float]] = []
        for d in self._prev_dyn_tracks:
            if d.is_confirmed_or_coasted and d.hits >= arb.min_dyn_hits:
                wspd = math.hypot(d.vx + ego.vx_right_mps, d.vy + ego.vy_fwd_mps)
                min_w = (
                    arb.min_wspd_vru_mps
                    if (d.class_hint == "VRU" and d.major_size < arb.vru_max_major_m)
                    else arb.min_wspd_vehicle_mps
                )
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

        # Cross-Path Oriented-Box (OBB) Mutual Exclusion (Dynamic-First)
        active_dyn = []
        for d in dynamic_tracks:
            if d.is_confirmed_or_coasted and d.hits >= arb.min_dyn_hits:
                wspd = math.hypot(d.vx + ego.vx_right_mps, d.vy + ego.vy_fwd_mps)
                min_w = (
                    arb.min_wspd_vru_mps
                    if (d.class_hint == "VRU" and d.major_size < arb.vru_max_major_m)
                    else arb.min_wspd_vehicle_mps
                )
                if wspd >= min_w:
                    active_dyn.append(d)

        def _overlaps_dyn_obb(px: float, py: float, extra_pad: float) -> bool:
            return any(
                obb_overlaps(
                    px, py, d.x, d.y, max(d.major_size, 1.4), max(d.minor_size, 1.0), d.orientation_deg, extra_pad
                )
                for d in active_dyn
            )

        if active_dyn:
            if static_tracks:
                static_tracks = [
                    st
                    for st in static_tracks
                    if not _overlaps_dyn_obb(
                        st.x, st.y, arb.static_overlap_pad_m + 0.5 * min(st.minor_size, arb.static_overlap_minor_cap_m)
                    )
                ]
            if road_corridor is not None and road_corridor.detected_structures:
                road_corridor.detected_structures = [
                    s
                    for s in road_corridor.detected_structures
                    if s.label not in ("ROAD_OBJECT", "HARD_GUARD")
                    or not _overlaps_dyn_obb(s.cx_m, s.cy_m, arb.struct_overlap_pad_m)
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

        # Stage B: Vision-Supervised Probabilistic Noise Gate + 4-Class Dynamic Semantic Upgrade
        if self.stage_b_classifier.enabled and all_tracks:
            interim_res = PerceptionFrameResult(
                frame_number=frame_number,
                mono_ns=mono_ns,
                ego_state=ego,
                point_annotations=annotations,
                tracks=all_tracks,
                occupancy_grid=grid_snap,
                road_corridor=road_corridor,
            )
            all_tracks = self.stage_b_classifier.apply(
                frame_idx=frame_number,
                dt_s=dt_s,
                xr=xr,
                yr=yr,
                zr_up=zr_up,
                vr=vr,
                snr_db=snr_db,
                result=interim_res,
            )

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
