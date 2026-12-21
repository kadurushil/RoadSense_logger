"""
========================================================================================
Stage 1: Physics Preprocessor & Motion Classifier (`physics/physics_preprocessor.py`)
========================================================================================

WHAT THIS FILE DOES:
  Transforms raw radar detections `(xr, yr, zr, vr, snr_db)` into rich `PointAnnotations`
  (polar range/azimuth, lever-arm compensated `world_vr`, Excess SNR, Z-trust weight,
  `MOTION_STATIC/DYNAMIC/JITTER_AMBIGUOUS`, `MULTIPATH_*`, `CLUTTER_*`, `scene_zone`).

HOW IT WORKS:
  1. Computes Range-CFAR & Two-Way Azimuth-Gain compensated `excess_snr_db` (flat across
     5..80 m) and inverse-variance Gaussian `z_trust_weight` (decays to 0 beyond ~15 m).
  2. Computes lever-arm compensated `world_vr = vr + v_sens_x*sin(th) + v_sens_y*cos(th)`.
  3. Classifies motion using a standstill floor (0.62 m/s) or a moving speed/azimuth/yaw
     adaptive residual gate.
  4. Applies 3 anti-leakage priors:
       - Static occupancy prior + +-15.18 m/s BPM Doppler-fold demotion.
       - Facade breakout guard on `ZONE_ROAD_BOUNDARY`.
       - Cluster-level static veto (demotes +-1..2 m/s Doppler FFT leakage tails around
         bright 25-35 dB stationary parked cars).
  5. Delegates 6-detector multipath flagging to `physics/multipath_tagger.py`.

HOW THIS DIFFERS FROM / EXCELS OVER THE OLD ONBOARD TI TLV3 TRACKER:
  - Old tracker: used raw uncompensated SNR (which drops -3.1 dB/dec and rolls off at
    high azimuths), had no lever-arm compensation on turns, no BPM fold guard, and fed
    bright parked-car Doppler FFT leakage directly into dynamic track birth.
  - Custom tracker: flat Excess SNR + Z-trust + cluster static veto eliminates parked-car
    ghosts and BPM-aliased wall tracks before clustering even runs.

C++ MIRROR: `app/src/main/cpp/radar_perception_core/src/physics/physics_preprocessor.cpp`
TUNING:     `tuning.py -> PhysicsTuning` & `profile.py -> RadarSensorProfile`
========================================================================================
"""

from __future__ import annotations

import math
from typing import Optional

import numpy as np

from ..data_models import (
    CLUTTER_MULTIPATH,
    CLUTTER_NOISE,
    CLUTTER_OBJECT,
    MOTION_DYNAMIC,
    MOTION_JITTER_AMBIGUOUS,
    MOTION_STATIC,
    MULTIPATH_NONE,
    ZONE_DRIVABLE_ROAD,
    ZONE_ROAD_BOUNDARY,
    EgoState,
    PointAnnotations,
)
from ..profile import RadarSensorProfile
from ..tuning import DEFAULT_TUNING, PhysicsTuning
from .multipath_tagger import tag_multipath_points


class PointPhysicsPreprocessor:
    """Stateless per-frame physics annotator and geometric multipath tagger."""

    def __init__(
        self,
        profile: RadarSensorProfile,
        tuning: Optional[PhysicsTuning] = None,
    ) -> None:
        self.profile = profile
        self.tuning = tuning or DEFAULT_TUNING.physics

    def process(
        self,
        xr: np.ndarray,
        yr: np.ndarray,
        zr: np.ndarray,
        vr: np.ndarray,
        snr_db: np.ndarray,
        ego: EgoState,
        left_guardrail_x: float = float("nan"),
        right_guardrail_x: float = float("nan"),
        static_occ_prior: Optional[np.ndarray] = None,
        zone_grid_prior: Optional[np.ndarray] = None,
        grid_x_min: float = -30.0,
        grid_y_min: float = 0.0,
        grid_cell_size: float = 0.5,
    ) -> PointAnnotations:
        t = self.tuning
        n = xr.size
        if n == 0:
            return PointAnnotations(
                range_m=np.empty(0, dtype=np.float32),
                azimuth_rad=np.empty(0, dtype=np.float32),
                world_vr_mps=np.empty(0, dtype=np.float32),
                excess_snr_db=np.empty(0, dtype=np.float32),
                z_trust_weight=np.empty(0, dtype=np.float32),
                motion_class=np.empty(0, dtype=np.uint8),
                multipath_flag=np.empty(0, dtype=np.uint8),
                assigned_track_id=np.empty(0, dtype=np.int32),
                clutter_hint=np.empty(0, dtype=np.uint8),
                scene_zone=np.empty(0, dtype=np.uint8),
            )

        x = xr.astype(np.float64)
        y = yr.astype(np.float64)
        v = vr.astype(np.float64)
        s = snr_db.astype(np.float64)

        rr = np.hypot(x, y)
        az_rad = np.arctan2(x, np.maximum(y, 1e-3))
        az_deg = np.degrees(az_rad)
        sin_th = np.sin(az_rad)
        cos_th = np.cos(az_rad)

        excess_snr = self.profile.compute_excess_snr_db(s, rr, az_deg)
        z_trust = self.profile.compute_z_trust_weight(rr)

        # Lever-arm compensated world radial velocity
        v_sens_x = ego.vx_right_mps - ego.yaw_rate_radps * self.profile.mount_y_fwd_m
        v_sens_y = ego.vy_fwd_mps + ego.yaw_rate_radps * self.profile.mount_x_right_m
        world_vr = v + v_sens_x * sin_th + v_sens_y * cos_th

        # Adaptive motion classification
        ego_spd = math.hypot(ego.vx_right_mps, ego.vy_fwd_mps)
        motion = np.full(n, MOTION_STATIC, dtype=np.uint8)
        abs_wvr = np.abs(world_vr)
        if ego.is_standstill:
            dyn_thresh = self.profile.static_doppler_floor_mps
            amb_thresh = dyn_thresh * t.standstill_amb_ratio
            motion[abs_wvr > dyn_thresh] = MOTION_DYNAMIC
            motion[(abs_wvr > amb_thresh) & (abs_wvr <= dyn_thresh)] = MOTION_JITTER_AMBIGUOUS
        else:
            base_gate = max(self.profile.moving_world_vr_static_gate_mps, t.moving_base_gate_min_mps)
            dyn_thresh_arr = np.maximum(
                base_gate,
                t.moving_gate_base_mps
                + t.moving_gate_lat_speed_gain * ego_spd * np.abs(sin_th)
                + t.moving_gate_yaw_gain * abs(ego.yaw_rate_radps),
            )
            motion[abs_wvr > dyn_thresh_arr] = MOTION_DYNAMIC

        # Static occupancy prior gate & BPM aliasing guard
        on_static_wall = np.zeros(n, dtype=bool)
        scene_zone = np.full(n, ZONE_DRIVABLE_ROAD, dtype=np.uint8)
        g_ix = np.floor((x - grid_x_min) / grid_cell_size).astype(np.int32)
        g_iy = np.floor((y - grid_y_min) / grid_cell_size).astype(np.int32)
        if static_occ_prior is not None and n > 0:
            ny_g, nx_g = static_occ_prior.shape
            in_g = (g_ix >= 0) & (g_ix < nx_g) & (g_iy >= 0) & (g_iy < ny_g)
            if np.any(in_g):
                on_static_wall[in_g] = static_occ_prior[g_iy[in_g], g_ix[in_g]]
            v_u = self.profile.bpm_unambiguous_vel_mps
            k_fold = np.round(world_vr / v_u)
            is_bpm_fold = (np.abs(k_fold) >= 1.0) & (np.abs(world_vr - k_fold * v_u) <= t.bpm_fold_tol_mps)
            wall_demote = on_static_wall & (
                is_bpm_fold
                | (abs_wvr <= t.static_wall_demote_wvr_mps)
                | (ego.is_standstill & (abs_wvr >= t.static_wall_standstill_hi_wvr_mps))
            )
            motion[wall_demote] = MOTION_STATIC

        # Structural zone prior & facade breakout guard
        if zone_grid_prior is not None and n > 0:
            ny_z, nx_z = zone_grid_prior.shape
            in_z = (g_ix >= 0) & (g_ix < nx_z) & (g_iy >= 0) & (g_iy < ny_z)
            if np.any(in_z):
                scene_zone[in_z] = zone_grid_prior[g_iy[in_z], g_ix[in_z]]
            facade_demote = (
                (scene_zone == ZONE_ROAD_BOUNDARY)
                & (motion == MOTION_DYNAMIC)
                & (abs_wvr <= t.facade_demote_wvr_mps)
            )
            motion[facade_demote] = MOTION_STATIC

        # Cluster-level static veto (suppresses bright parked-car Doppler FFT leakage)
        dx_xy = None
        dy_xy = None
        if n >= 2:
            dx_xy = x[:, None] - x[None, :]
            dy_xy = y[:, None] - y[None, :]
            d2_xy = dx_xy * dx_xy + dy_xy * dy_xy
            r2_anc = t.anchor_radius_m * t.anchor_radius_m
            static_anchor = (
                (motion == MOTION_STATIC)
                & (abs_wvr <= t.anchor_max_wvr_mps)
                & (rr >= t.anchor_min_range_m)
                & (s >= t.anchor_min_snr_db)
            )
            if np.any(static_anchor):
                dsnr_sa = s[:, None] - s[None, :]
                near_anchor_cnt = np.sum(static_anchor[:, None] & (d2_xy <= r2_anc), axis=0)
                stronger_anchor = np.any(
                    static_anchor[:, None]
                    & (d2_xy <= r2_anc)
                    & (s[:, None] >= t.anchor_strong_snr_db)
                    & (dsnr_sa >= t.anchor_strong_dsnr_db),
                    axis=0,
                )
                fft_leak_demote = (
                    (motion == MOTION_DYNAMIC)
                    & (abs_wvr <= t.fft_leak_max_wvr_mps)
                    & ((near_anchor_cnt >= t.fft_leak_min_anchors) | stronger_anchor)
                )
                motion[fft_leak_demote] = MOTION_STATIC

        mp_flag = np.full(n, MULTIPATH_NONE, dtype=np.uint8)
        clutter = np.full(n, CLUTTER_OBJECT, dtype=np.uint8)
        bad_geom = (
            (rr < t.bad_geom_min_range_m)
            | (y < t.bad_geom_min_y_m)
            | (np.abs(az_deg) > t.bad_geom_max_abs_az_deg)
        )
        clutter[bad_geom] = CLUTTER_NOISE

        tag_multipath_points(
            mp_flag=mp_flag,
            x=x,
            y=y,
            zr=zr,
            rr=rr,
            v=v,
            az_deg=az_deg,
            s=s,
            excess_snr=excess_snr,
            world_vr=world_vr,
            abs_wvr=abs_wvr,
            motion=motion,
            scene_zone=scene_zone,
            ego_spd=ego_spd,
            on_static_wall=on_static_wall,
            left_guardrail_x=left_guardrail_x,
            right_guardrail_x=right_guardrail_x,
            dx_xy=dx_xy,
            dy_xy=dy_xy,
            profile=self.profile,
            tuning=t,
        )
        clutter[mp_flag != MULTIPATH_NONE] = CLUTTER_MULTIPATH

        return PointAnnotations(
            range_m=rr.astype(np.float32),
            azimuth_rad=az_rad.astype(np.float32),
            world_vr_mps=world_vr.astype(np.float32),
            excess_snr_db=excess_snr.astype(np.float32),
            z_trust_weight=z_trust.astype(np.float32),
            motion_class=motion,
            multipath_flag=mp_flag,
            assigned_track_id=np.full(n, -1, dtype=np.int32),
            clutter_hint=clutter,
            scene_zone=scene_zone,
        )
