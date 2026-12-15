"""
Stage 1: Physics Preprocessor & Non-Destructive Geometric Multipath Tagger (Plan #132).

Replaces onboard `detectAndFilterReflections.py` (which deleted 33.3% of same-row real Vision
pairs!) with four physics-verified multipath detectors:
  1. Azimuth Sidelobe: tight |dR| < 0.8m, |dvr| < 0.40m/s, |dAz| > 8 deg AND dSNR >= 10.5 dB.
  2. Double-Bounce: R_j ~ 2*R_i, vr_j ~ 2*vr_i, |dAz| < 6 deg, dSNR >= 5.0 dB.
  3. Trailing Wake: R_j - R_i in [1.0, 6.5]m behind strong target, |dAz| < 3.5 deg, dSNR >= 8.0 dB.
  4. Mirror-Wall Ghost: dynamic reflection mirrored outside detected guardrail line.

All flags are non-destructive annotations on PointAnnotations so downstream modules and
Part 2's Auto-Labeler retain full observability.
"""

from __future__ import annotations

import math
from typing import Optional

import numpy as np

from .profile import RadarSensorProfile
from .data_models import (
    CLUTTER_MULTIPATH,
    CLUTTER_NOISE,
    CLUTTER_OBJECT,
    MOTION_DYNAMIC,
    MOTION_JITTER_AMBIGUOUS,
    MOTION_STATIC,
    MULTIPATH_BPM_GHOST,
    MULTIPATH_DOUBLE_BOUNCE,
    MULTIPATH_MIRROR_WALL,
    MULTIPATH_NONE,
    MULTIPATH_PARALLEL_WALL_BOUNCE,
    MULTIPATH_SIDELOBE,
    MULTIPATH_WAKE,
    ZONE_BEYOND_STRUCTURE,
    ZONE_DRIVABLE_ROAD,
    ZONE_ROAD_BOUNDARY,
    EgoState,
    PointAnnotations,
)


class PointPhysicsPreprocessor:
    """Stateless per-frame physics annotator and geometric multipath tagger."""

    def __init__(self, profile: RadarSensorProfile) -> None:
        self.profile = profile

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

        # Empirical Range-CFAR + Azimuth-Gain compensated Excess SNR & Z-trust weight
        excess_snr = self.profile.compute_excess_snr_db(s, rr, az_deg)
        z_trust = self.profile.compute_z_trust_weight(rr)

        # Lever-arm compensated world radial velocity:
        # Sensor translational velocity in sensor frame:
        #   v_sens_x = vx_ego - omega_z * y_mount   (left turn omega>0 moves front bumper left = -X)
        #   v_sens_y = vy_ego + omega_z * x_mount
        v_sens_x = ego.vx_right_mps - ego.yaw_rate_radps * self.profile.mount_y_fwd_m
        v_sens_y = ego.vy_fwd_mps + ego.yaw_rate_radps * self.profile.mount_x_right_m
        world_vr = v + v_sens_x * sin_th + v_sens_y * cos_th

        # Adaptive motion classification
        ego_spd = math.hypot(ego.vx_right_mps, ego.vy_fwd_mps)
        motion = np.full(n, MOTION_STATIC, dtype=np.uint8)
        abs_wvr = np.abs(world_vr)
        if ego.is_standstill:
            # Phase 1 standstill floor absorbs +-1 Doppler FFT bin (0.47 m/s)
            dyn_thresh = self.profile.static_doppler_floor_mps
            amb_thresh = dyn_thresh * 0.65
            motion[abs_wvr > dyn_thresh] = MOTION_DYNAMIC
            motion[(abs_wvr > amb_thresh) & (abs_wvr <= dyn_thresh)] = MOTION_JITTER_AMBIGUOUS
        else:
            # Moving speed- and azimuth-adaptive residual gate (absorbs turn/latency coupling)
            base_gate = max(self.profile.moving_world_vr_static_gate_mps, 0.90)
            dyn_thresh_arr = np.maximum(
                base_gate,
                0.78 + 0.10 * ego_spd * np.abs(sin_th) + 0.55 * abs(ego.yaw_rate_radps),
            )
            motion[abs_wvr > dyn_thresh_arr] = MOTION_DYNAMIC

        # Upgrade 3: Stronger Static Occupancy Prior Gate & BPM Aliasing Guard
        # When a point lands on an already-confirmed static occupancy cell, require a solid breakout
        # velocity (> 2.55 m/s) or demote BPM folds / Doppler FFT leakage cleanly back to static.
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
            # Distance of world_vr to nearest nonzero integer multiple of v_unamb (+-15.18, +-30.36)
            k_fold = np.round(world_vr / v_u)
            is_bpm_fold = (np.abs(k_fold) >= 1.0) & (np.abs(world_vr - k_fold * v_u) <= 3.5)
            wall_demote = on_static_wall & (
                is_bpm_fold
                | (abs_wvr <= 1.95)
                | (ego.is_standstill & (abs_wvr >= 7.0))
            )
            motion[wall_demote] = MOTION_STATIC

        # Plan #132B: Structural Zone Prior (warped 50ms BEV corridor & wall/building zones)
        if zone_grid_prior is not None and n > 0:
            ny_z, nx_z = zone_grid_prior.shape
            in_z = (g_ix >= 0) & (g_ix < nx_z) & (g_iy >= 0) & (g_iy < ny_z)
            if np.any(in_z):
                scene_zone[in_z] = zone_grid_prior[g_iy[in_z], g_ix[in_z]]
            # Facade Breakout Guard: points sitting directly on a confirmed wall/building facade
            # require stronger radial velocity (> 2.2 m/s) to break out as dynamic.
            facade_demote = (scene_zone == ZONE_ROAD_BOUNDARY) & (motion == MOTION_DYNAMIC) & (abs_wvr <= 2.20)
            motion[facade_demote] = MOTION_STATIC

        # Upgrade 2: Cluster-Level Static Veto (beats bright parked-car Doppler FFT leakage!)
        # Strong stationary metallic cars (~25-35 dB) smear across +-2..3 Doppler bins at the exact
        # same (x, y), leaving 0 m/s static anchor points at the peak alongside +-1.0..1.9 m/s tails.
        # Note: static anchors do NOT require ego-motion standstill; a moving ego still sees vr = -v_ego
        # on stationary parked cars!
        dx_xy = None
        dy_xy = None
        d2_xy = None
        if n >= 2:
            dx_xy = x[:, None] - x[None, :]
            dy_xy = y[:, None] - y[None, :]
            d2_xy = dx_xy * dx_xy + dy_xy * dy_xy
            static_anchor = (motion == MOTION_STATIC) & (abs_wvr <= 0.72) & (rr >= 1.5) & (s >= 18.5)
            if np.any(static_anchor):
                dsnr_sa = s[:, None] - s[None, :]
                near_anchor_cnt = np.sum(static_anchor[:, None] & (d2_xy <= (0.85 * 0.85)), axis=0)
                stronger_anchor = np.any(
                    static_anchor[:, None] & (d2_xy <= (0.85 * 0.85)) & (s[:, None] >= 21.0) & (dsnr_sa >= 2.0),
                    axis=0,
                )
                fft_leak_demote = (
                    (motion == MOTION_DYNAMIC)
                    & (abs_wvr <= 2.05)
                    & ((near_anchor_cnt >= 2) | stronger_anchor)
                )
                motion[fft_leak_demote] = MOTION_STATIC

        # Geometric Multipath Tagger (O(N^2) with N <= 256 -> <0.15 ms)
        mp_flag = np.full(n, MULTIPATH_NONE, dtype=np.uint8)
        clutter = np.full(n, CLUTTER_OBJECT, dtype=np.uint8)

        # Mark near-bumper self-reflections (e.g., 0.60 m front bumper/bracket) & out-of-FOV as noise
        bad_geom = (rr < 1.35) | (y < 1.0) | (np.abs(az_deg) > 62.0)
        clutter[bad_geom] = CLUTTER_NOISE

        # 0) 3-TX BPM-MIMO Grating-Lobe / TX2 Elevation Phase-Inversion Ghost Filter:
        # When TI AWR1843 3-TX BPM velocity disambiguation mis-unwraps a static reflector by
        # +-k * 15.18 m/s (pi rad phase error), TX2 elevation phase flips by 180 deg, throwing
        # the ghost to |elevation| ~ 25..45 deg (-10..-40 m underground!) along fixed V-shaped
        # azimuth grating lobes, while real road vehicles have median |elev| = 6.5 deg (P90=14.4 deg).
        z_arr = zr.astype(np.float64)
        r3 = np.sqrt(x * x + y * y + z_arr * z_arr)
        abs_elev_deg = np.degrees(np.arcsin(np.clip(np.abs(z_arr) / np.maximum(r3, 1e-3), 0.0, 1.0)))
        v_u = self.profile.bpm_unambiguous_vel_mps
        k_fold_all = np.round(world_vr / v_u)
        near_bpm_fold_all = (np.abs(k_fold_all) >= 1.0) & (np.abs(world_vr - k_fold_all * v_u) <= 3.5)
        is_bpm_ghost = (
            (near_bpm_fold_all & (abs_elev_deg >= 19.0))
            | ((abs_elev_deg >= 27.0) & ((z_arr < -5.5) | (z_arr > 6.5)))
        )
        mp_flag[is_bpm_ghost] = MULTIPATH_BPM_GHOST

        if n >= 2:
            p = self.profile
            dr = np.abs(rr[:, None] - rr[None, :])
            dv = np.abs(v[:, None] - v[None, :])
            daz = np.abs(az_deg[:, None] - az_deg[None, :])
            dsnr = s[:, None] - s[None, :]  # >0 means i is stronger than j

            # 1) Azimuth sidelobe: j is ghost of much stronger i at same range & Doppler
            sl_hits = (
                (dr < p.sidelobe_dr_m)
                & (dv < p.sidelobe_dvr_mps)
                & (daz > p.sidelobe_min_daz_deg)
                & (dsnr >= p.sidelobe_min_dsnr_db)
            )
            is_sl_ghost = np.any(sl_hits, axis=0)
            mp_flag[is_sl_ghost] = MULTIPATH_SIDELOBE

            # 2) Double-bounce: j at ~2*R_i and ~2*v_i along same ray
            r_2x = np.abs(rr[None, :] - 2.0 * rr[:, None])
            v_2x = np.abs(v[None, :] - 2.0 * v[:, None])
            db_hits = (
                (rr[:, None] >= 2.5)
                & (rr[:, None] <= 35.0)
                & (r_2x < p.double_bounce_dr_m)
                & (v_2x < p.double_bounce_dvr_mps)
                & (daz < p.double_bounce_max_daz_deg)
                & (dsnr >= p.double_bounce_min_dsnr_db)
            )
            is_db_ghost = (mp_flag == MULTIPATH_NONE) & np.any(db_hits, axis=0)
            mp_flag[is_db_ghost] = MULTIPATH_DOUBLE_BOUNCE

            # 3) Trailing wake behind strong close reflector (road/underbody bounce)
            r_behind = rr[None, :] - rr[:, None]
            wk_hits = (
                (rr[:, None] >= 3.0)
                & (r_behind >= p.wake_behind_min_m)
                & (r_behind <= p.wake_behind_max_m)
                & (daz < p.wake_max_daz_deg)
                & (dv < 0.55)
                & (dsnr >= p.wake_min_dsnr_db)
                & (excess_snr[None, :] < 0.0)
            )
            is_wk_ghost = (mp_flag == MULTIPATH_NONE) & np.any(wk_hits, axis=0)
            mp_flag[is_wk_ghost] = MULTIPATH_WAKE

            # 4) Mirror-wall ghost outside detected lateral guardrail
            for wall_x, is_right_wall in ((left_guardrail_x, False), (right_guardrail_x, True)):
                if not math.isfinite(wall_x):
                    continue
                if is_right_wall:
                    beyond_wall = x > (wall_x + 0.6)
                    inside_road = x < (wall_x - 0.3)
                else:
                    beyond_wall = x < (wall_x - 0.6)
                    inside_road = x > (wall_x + 0.3)
                if not (np.any(beyond_wall) and np.any(inside_road)):
                    continue
                x_mirrored = 2.0 * wall_x - x[:, None]  # mirror of inside point i
                dy_m = np.abs(y[:, None] - y[None, :])
                dx_m = np.abs(x_mirrored - x[None, :])
                mw_hits = (
                    inside_road[:, None]
                    & beyond_wall[None, :]
                    & (motion[None, :] == MOTION_DYNAMIC)
                    & (dx_m < 1.8)
                    & (dy_m < 2.2)
                    & (dv < 0.9)
                    & (dsnr >= 3.0)
                )
                is_mw = (mp_flag == MULTIPATH_NONE) & np.any(mw_hits, axis=0)
                mp_flag[is_mw] = MULTIPATH_MIRROR_WALL

        # 5) Upgrade 4: Parallel-Wall vr ~ 0 Double-Bounce Filter (alley wall <-> ego body bounce)
        # Constant path-length bounces along close parallel walls stay near raw vr ~ 0 while moving,
        # masquerading as vehicles pacing ego at y=2..10 m on the wall line.
        if ego_spd >= 2.0 and n > 0:
            near_wall_band = (
                (mp_flag == MULTIPATH_NONE)
                & (y >= 1.2)
                & (y <= 10.5)
                & (np.abs(x) >= 1.2)
                & (np.abs(x) <= 6.0)
                & (np.abs(v) <= 1.15)
                & (abs_wvr >= 1.6)
            )
            if np.any(near_wall_band):
                adj_wall = on_static_wall.copy()
                if math.isfinite(left_guardrail_x):
                    adj_wall |= np.abs(x - left_guardrail_x) <= 2.2
                if math.isfinite(right_guardrail_x):
                    adj_wall |= np.abs(x - right_guardrail_x) <= 2.2
                if dx_xy is not None and dy_xy is not None:
                    wall_pts = (motion == MOTION_STATIC) & (abs_wvr <= 0.72) & (rr >= 1.5)
                    if np.any(wall_pts):
                        in_wall_nbr = np.sum(
                            wall_pts[:, None] & (np.abs(dx_xy) <= 1.6) & (np.abs(dy_xy) <= 2.2),
                            axis=0,
                        )
                        adj_wall |= in_wall_nbr >= 2
                mp_flag[near_wall_band & adj_wall] = MULTIPATH_PARALLEL_WALL_BOUNCE

        # 6) Plan #132B: Behind-Wall / Behind-Building Dynamic Multipath Suppression
        # Real vehicles cannot physically travel behind a confirmed solid concrete wall or building.
        behind_dyn = (
            (mp_flag == MULTIPATH_NONE)
            & (motion == MOTION_DYNAMIC)
            & (scene_zone == ZONE_BEYOND_STRUCTURE)
        )
        mp_flag[behind_dyn] = MULTIPATH_MIRROR_WALL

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
