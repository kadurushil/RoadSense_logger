"""
========================================================================================
Stage B Track-Level Feature Extractor (`tools/radar_classifier/feature_extractor.py`)
========================================================================================

Computes 42 automotive radar track features spanning 7 orthogonal families (A-G) for
every confirmed/coasted track emitted by `RadarPerceptionEngine` / `NativeRadarPerceptionEngine`.

Every feature is designed to be computed cleanly in zero-heap C++17 (< 25 us/frame) using
only per-slot scalar EMAs/ring history + frame point annotations + DOGMa/corridor context.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np

from tools.radar_perception_core.data_models import (
    CLUTTER_BUILDING,
    CLUTTER_FOLIAGE,
    CLUTTER_GUARDRAIL,
    EgoState,
    OccupancyGridSnapshot,
    PerceptionFrameResult,
    PointAnnotations,
    RoadCorridorState,
    TrackOutput,
)

# Canonical ordered 42-feature schema (exact index mapping shared by EDA, Training & C++17)
FEATURE_NAMES: Tuple[str, ...] = (
    # Family A: Amplitude, RCS & Scintillation (8)
    "excess_snr_mean_db",
    "excess_snr_max_db",
    "rcs_proxy_p50_db",
    "rcs_proxy_p90_db",
    "snr_spatial_std_db",
    "snr_temporal_std_db",
    "snr_range_slope",
    "snr_above_bg_margin_db",
    # Family B: Cardinality, Spread & PCA Shape (9)
    "num_points_mean",
    "num_points_max",
    "num_points_std",
    "num_points_range_norm",
    "major_size_m",
    "minor_size_m",
    "area_m2",
    "aspect_ratio",
    "point_density",
    "ori_vel_align_deg",
    # Family C: Kinematics, Micro-Doppler & Physics Consistency (9)
    "world_speed_mps",
    "world_speed_std_mps",
    "accel_mag_mps2",
    "radial_vel_spread_mps",
    "doppler_geom_err_mps",
    "world_displacement_m",
    "straightness_ratio",
    "lat_to_lon_vel_ratio",
    "bpm_alias_prox_mps",
    # Family D: Track Lifecycle & Kinematic Innovation (5)
    "age_frames",
    "hits",
    "hit_rate",
    "miss_streak_max",
    "pred_pos_err_ema_m",
    "existence_prob",
    # Family E: Viewing Geometry & Trusted Elevation (4)
    "range_m",
    "abs_azimuth_deg",
    "z_trusted_mean_m",
    "z_trusted_std_m",
    # Family F: Multipath & Relational Multi-Target Context (3)
    "multipath_tag_frac",
    "brighter_same_range_dsnr_db",
    "behind_bright_target_score",
    # Family G: DOGMa & Road Corridor Context (5)
    "scene_zone",
    "d_lat_road_center_m",
    "dogma_occ_under",
    "dogma_foliage_frac_under",
    "is_stationary_flag",
)

NUM_FEATURES = len(FEATURE_NAMES)


def _expected_car_points(r_m: float) -> float:
    """Empirical smooth expected point count for a car at range r_m (from Vision priors)."""
    if r_m <= 15.0:
        return 5.0
    if r_m <= 30.0:
        return 5.0 - 2.0 * ((r_m - 15.0) / 15.0)
    if r_m <= 50.0:
        return 3.0 - 1.0 * ((r_m - 30.0) / 20.0)
    return 2.0


@dataclass
class _TrackHistoryState:
    """Lightweight per-tid temporal accumulator (mirrorable as a fixed C++17 POD slot)."""

    tid: int
    last_seen_frame: int = 0
    birth_x_w: float = 0.0
    birth_y_w: float = 0.0
    prev_x: float = 0.0
    prev_y: float = 0.0
    prev_vx: float = 0.0
    prev_vy: float = 0.0
    prev_r: float = 0.0
    cum_path_len_m: float = 0.0
    cum_dr_meas_m: float = 0.0
    cum_dr_dop_m: float = 0.0
    cum_dt_s: float = 0.0
    pred_err_ema_m: float = 0.0
    max_pts: int = 0
    max_miss_streak: int = 0
    snr_hist: deque = field(default_factory=lambda: deque(maxlen=12))
    r_hist: deque = field(default_factory=lambda: deque(maxlen=12))
    pts_hist: deque = field(default_factory=lambda: deque(maxlen=12))
    wspd_hist: deque = field(default_factory=lambda: deque(maxlen=12))


class TrackFeatureExtractor:
    """
    Stateful per-session extractor producing a `(len(tracks), NUM_FEATURES)` float32 matrix
    each frame. Maintains a 200-frame rolling static background SNR median and per-tid
    temporal ring buffers warped by ego motion.
    """

    def __init__(self, bg_window_frames: int = 200) -> None:
        self._bg_medians: deque = deque(maxlen=bg_window_frames)
        self._bg_snr_ref: float = 0.0
        self._histories: Dict[int, _TrackHistoryState] = {}

    def reset(self) -> None:
        self._bg_medians.clear()
        self._bg_snr_ref = 0.0
        self._histories.clear()

    def _warp_histories(self, ego: EgoState) -> None:
        if ego.is_standstill:
            return
        c = math.cos(ego.delta_yaw_rad)
        s = math.sin(ego.delta_yaw_rad)
        dx = float(ego.delta_x_m)
        dy = float(ego.delta_y_m)
        for st in self._histories.values():
            bx = st.birth_x_w - dx
            by = st.birth_y_w - dy
            st.birth_x_w = bx * c + by * s
            st.birth_y_w = -bx * s + by * c
            px = st.prev_x - dx
            py = st.prev_y - dy
            st.prev_x = px * c + py * s
            st.prev_y = -px * s + py * c

    def extract_frame(
        self,
        frame_idx: int,
        dt_s: float,
        xr: np.ndarray,
        yr: np.ndarray,
        zr_up: np.ndarray,
        vr: np.ndarray,
        snr_db: np.ndarray,
        result: PerceptionFrameResult,
        tracks: Optional[List[TrackOutput]] = None,
    ) -> Tuple[List[TrackOutput], np.ndarray]:
        """
        Extracts the `NUM_FEATURES`-dim feature vector for every track in `tracks`
        (defaults to `result.confirmed_tracks`).
        """
        ego = result.ego_state
        ann: PointAnnotations = result.point_annotations
        grid: Optional[OccupancyGridSnapshot] = result.occupancy_grid
        corridor: Optional[RoadCorridorState] = result.road_corridor
        trks = list(result.confirmed_tracks) if tracks is None else list(tracks)

        # 1. Update rolling 200-frame scene background median excess SNR (static points)
        if ann.excess_snr_db.size > 0:
            stat_m = ann.motion_class == 0
            if np.any(stat_m):
                self._bg_medians.append(float(np.median(ann.excess_snr_db[stat_m])))
            else:
                self._bg_medians.append(float(np.median(ann.excess_snr_db)))
            self._bg_snr_ref = float(np.median(self._bg_medians))

        # 2. Ego-warp active track histories & prune stale slots
        self._warp_histories(ego)
        stale = [tid for tid, st in self._histories.items() if frame_idx - st.last_seen_frame > 15]
        for tid in stale:
            del self._histories[tid]

        n_t = len(trks)
        if n_t == 0:
            return trks, np.empty((0, NUM_FEATURES), dtype=np.float32)

        # Precompute point-cloud polar arrays once per frame
        n_pts = xr.size
        if n_pts > 0:
            px = xr.astype(np.float64, copy=False)
            py = yr.astype(np.float64, copy=False)
            pz = zr_up.astype(np.float64, copy=False)
            pvr = vr.astype(np.float64, copy=False)
            psnr = snr_db.astype(np.float64, copy=False)
            pr = ann.range_m.astype(np.float64, copy=False)
            paz_deg = np.degrees(ann.azimuth_rad.astype(np.float64, copy=False))
            pex_snr = ann.excess_snr_db.astype(np.float64, copy=False)
            pz_trust = ann.z_trust_weight.astype(np.float64, copy=False)
            pmp = ann.multipath_flag
            ptid = ann.assigned_track_id
            # RCS proxy (raw SNR + 40 log10 R; excess_snr already encodes -2G(theta) relative shift)
            prcs = psnr + 40.0 * np.log10(np.maximum(pr, 1.0))
        else:
            px = py = pz = pvr = psnr = pr = paz_deg = pex_snr = pz_trust = prcs = np.empty(0, dtype=np.float64)
            pmp = np.empty(0, dtype=np.uint8)
            ptid = np.empty(0, dtype=np.int32)

        # Precompute track centers/ranges/az/snr for inter-track relational features
        trk_r = np.array([math.hypot(t.x, t.y) for t in trks], dtype=np.float64)
        trk_az = np.array([math.degrees(math.atan2(t.x, max(t.y, 1e-3))) for t in trks], dtype=np.float64)
        trk_snr = np.array([float(t.excess_snr_mean) for t in trks], dtype=np.float64)

        out = np.full((n_t, NUM_FEATURES), np.nan, dtype=np.float32)

        for i, t in enumerate(trks):
            tid = int(t.tid)
            r_m = float(trk_r[i])
            az_deg = float(trk_az[i])
            abs_az = abs(az_deg)

            # Associate points owned by this track (assigned_track_id for D*, spatial box for S*)
            if n_pts > 0:
                if t.point_indices:
                    idx_arr = np.asarray(t.point_indices, dtype=np.int32)
                    idx_arr = idx_arr[(idx_arr >= 0) & (idx_arr < n_pts)]
                else:
                    owned = ptid == tid
                    if np.any(owned):
                        idx_arr = np.flatnonzero(owned)
                    else:
                        # Fallback spatial gather for DOGMa S* / promoted slots
                        rad = max(1.25, 0.55 * max(t.major_size, t.minor_size))
                        near = ((px - t.x) ** 2 + (py - t.y) ** 2) <= (rad * rad)
                        idx_arr = np.flatnonzero(near)
            else:
                idx_arr = np.empty(0, dtype=np.int32)

            k_pts = int(idx_arr.size)
            eff_npts = max(int(t.num_points), k_pts)

            # World velocity
            wvx = float(t.vx + ego.vx_right_mps)
            wvy = float(t.vy + ego.vy_fwd_mps)
            wspd = math.hypot(wvx, wvy)
            accel_mag = math.hypot(float(t.ax), float(t.ay))

            # Track radial velocity in sensor frame
            sin_th = math.sin(math.radians(az_deg))
            cos_th = math.cos(math.radians(az_deg))
            vr_est = float(t.vx * sin_th + t.vy * cos_th)
            if k_pts > 0:
                vr_meas = float(np.median(pvr[idx_arr]))
            else:
                vr_meas = vr_est

            # Update per-tid history
            st = self._histories.get(tid)
            if st is None:
                st = _TrackHistoryState(
                    tid=tid,
                    last_seen_frame=frame_idx,
                    birth_x_w=float(t.x),
                    birth_y_w=float(t.y),
                    prev_x=float(t.x),
                    prev_y=float(t.y),
                    prev_vx=float(t.vx),
                    prev_vy=float(t.vy),
                    prev_r=r_m,
                )
                self._histories[tid] = st
            else:
                step_dt = max(dt_s, 0.01) * max(1, frame_idx - st.last_seen_frame)
                # Prediction innovation proxy: compare current pos vs. previous ego-warped CV pred
                pred_x = st.prev_x + st.prev_vx * step_dt
                pred_y = st.prev_y + st.prev_vy * step_dt
                p_err = math.hypot(float(t.x) - pred_x, float(t.y) - pred_y)
                st.pred_err_ema_m = 0.30 * p_err + 0.70 * st.pred_err_ema_m if st.cum_dt_s > 0 else p_err

                step_dist = math.hypot(float(t.x) - st.prev_x, float(t.y) - st.prev_y)
                st.cum_path_len_m += step_dist
                st.cum_dr_meas_m += (r_m - st.prev_r)
                st.cum_dr_dop_m += vr_meas * step_dt
                st.cum_dt_s += step_dt

                st.prev_x = float(t.x)
                st.prev_y = float(t.y)
                st.prev_vx = float(t.vx)
                st.prev_vy = float(t.vy)
                st.prev_r = r_m
                st.last_seen_frame = frame_idx

            st.max_pts = max(st.max_pts, eff_npts)
            st.max_miss_streak = max(st.max_miss_streak, int(t.misses))
            ex_snr_val = float(np.mean(pex_snr[idx_arr])) if k_pts > 0 else float(t.excess_snr_mean)
            st.snr_hist.append(ex_snr_val)
            st.r_hist.append(r_m)
            st.pts_hist.append(float(eff_npts))
            st.wspd_hist.append(wspd)

            # --- Family A: Amplitude, RCS & Scintillation ---
            ex_snr_mean = ex_snr_val
            ex_snr_max = float(np.max(pex_snr[idx_arr])) if k_pts > 0 else ex_snr_mean
            if k_pts > 0:
                rcs_p50 = float(np.percentile(prcs[idx_arr], 50))
                rcs_p90 = float(np.percentile(prcs[idx_arr], 90))
                snr_spatial_std = float(np.std(pex_snr[idx_arr])) if k_pts >= 2 else 0.0
            else:
                rcs_p50 = ex_snr_mean + 21.8 + 40.0 * math.log10(max(r_m, 1.0))
                rcs_p90 = rcs_p50
                snr_spatial_std = 0.0

            snr_temp_std = float(np.std(st.snr_hist)) if len(st.snr_hist) >= 2 else 0.0
            if len(st.snr_hist) >= 3:
                ra = np.asarray(st.r_hist, dtype=np.float64)
                sa = np.asarray(st.snr_hist, dtype=np.float64)
                rv = float(np.var(ra))
                snr_r_slope = float(np.cov(ra, sa, ddof=0)[0, 1] / rv) if rv > 0.25 else 0.0
            else:
                snr_r_slope = 0.0
            snr_bg_margin = ex_snr_mean - self._bg_snr_ref

            # --- Family B: Cardinality, Spread & PCA Shape ---
            npts_mean = float(np.mean(st.pts_hist))
            npts_max = float(st.max_pts)
            npts_std = float(np.std(st.pts_hist)) if len(st.pts_hist) >= 2 else 0.0
            npts_rnorm = npts_mean / max(_expected_car_points(r_m), 1.0)
            maj = max(float(t.major_size), float(t.minor_size), 0.1)
            min_s = max(min(float(t.major_size), float(t.minor_size)), 0.1)
            area = maj * min_s
            aspect = maj / max(min_s, 0.2)
            density = npts_mean / max(area, 0.25)

            if wspd >= 0.8:
                vel_ang_deg = math.degrees(math.atan2(wvy, wvx)) % 180.0
                diff_ang = abs((float(t.orientation_deg) % 180.0) - vel_ang_deg)
                ori_vel_align = min(diff_ang, 180.0 - diff_ang)
            else:
                ori_vel_align = 90.0

            # --- Family C: Kinematics, Micro-Doppler & Physics Consistency ---
            wspd_std = float(np.std(st.wspd_hist)) if len(st.wspd_hist) >= 2 else 0.0
            radial_vel_spread = float(np.std(pvr[idx_arr])) if k_pts >= 2 else 0.0
            dop_geom_err = abs(st.cum_dr_meas_m - st.cum_dr_dop_m) / max(st.cum_dt_s, 0.25) if st.cum_dt_s >= 0.15 else 0.0
            world_disp = math.hypot(float(t.x) - st.birth_x_w, float(t.y) - st.birth_y_w)
            straightness = world_disp / max(st.cum_path_len_m, 0.25) if st.cum_path_len_m >= 0.25 else 1.0
            straightness = min(straightness, 1.0)
            lat_lon_ratio = abs(wvx) / max(abs(wvy), 0.3)
            bpm_prox = min(abs(abs(vr_meas) - 15.18), abs(abs(vr_meas) - 7.59))

            # --- Family D: Lifecycle & Innovation ---
            age_f = float(max(t.age_frames, 1))
            hits_f = float(max(t.hits, 1))
            hit_rate = min(1.0, hits_f / age_f)
            miss_max = float(st.max_miss_streak)
            pred_err_ema = float(st.pred_err_ema_m)
            ex_prob = float(t.existence_prob)

            # --- Family E: Viewing Geometry & Trusted Elevation ---
            z_mean = float("nan")
            z_std = float("nan")
            if k_pts > 0:
                zt_m = pz_trust[idx_arr] >= 0.35
                if np.any(zt_m):
                    zv = pz[idx_arr][zt_m]
                    z_mean = float(np.median(zv))
                    z_std = float(np.std(zv)) if zv.size >= 2 else 0.0

            # --- Family F: Multipath & Relational Context ---
            mp_frac = float(np.mean(pmp[idx_arr] > 0)) if k_pts > 0 else 0.0

            # Brighter same-range/same-Doppler reflector (continuous azimuth sidelobe feature!)
            brighter_dsnr = 0.0
            if n_pts > 0:
                same_rv = (np.abs(pr - r_m) <= 1.2) & (np.abs(pvr - vr_meas) <= 0.65) & (np.abs(paz_deg - az_deg) >= 8.0)
                if np.any(same_rv):
                    brighter_dsnr = max(0.0, float(np.max(pex_snr[same_rv])) - ex_snr_max)

            # Brighter track radially in front (1-7 m closer, same azimuth <= 5 deg -> wake / double-bounce)
            behind_score = 0.0
            for j in range(n_t):
                if j == i:
                    continue
                dr_front = r_m - trk_r[j]
                if 1.0 <= dr_front <= 7.5 and abs(az_deg - trk_az[j]) <= 5.5:
                    ds = trk_snr[j] - ex_snr_mean
                    if ds > behind_score:
                        behind_score = ds

            # --- Family G: DOGMa & Road Corridor Context ---
            scene_zone = 0.0
            d_lat_c = abs(float(t.x))
            if corridor is not None and len(corridor.x_center_m) > 0:
                yb = int(np.clip(round(float(t.y)) - 1, 0, len(corridor.x_center_m) - 1))
                d_lat_c = abs(float(t.x) - float(corridor.x_center_m[yb]))
                if corridor.zone_grid is not None:
                    gx = int(math.floor((float(t.x) + 30.0) / 0.5))
                    gy = int(math.floor(float(t.y) / 0.5))
                    if 0 <= gy < corridor.zone_grid.shape[0] and 0 <= gx < corridor.zone_grid.shape[1]:
                        scene_zone = float(corridor.zone_grid[gy, gx])

            dogma_occ = 0.0
            dogma_fol_frac = 0.0
            if grid is not None:
                gx = int(math.floor((float(t.x) - grid.x_min_m) / grid.cell_size_m))
                gy = int(math.floor((float(t.y) - grid.y_min_m) / grid.cell_size_m))
                if 0 <= gy < grid.ny and 0 <= gx < grid.nx:
                    y0, y1 = max(0, gy - 1), min(grid.ny, gy + 2)
                    x0, x1 = max(0, gx - 1), min(grid.nx, gx + 2)
                    patch_occ = grid.occ_prob[y0:y1, x0:x1]
                    patch_cls = grid.cell_class[y0:y1, x0:x1]
                    dogma_occ = float(np.max(patch_occ))
                    dogma_fol_frac = float(np.mean(patch_cls == CLUTTER_FOLIAGE))

            out[i] = np.array(
                [
                    ex_snr_mean, ex_snr_max, rcs_p50, rcs_p90, snr_spatial_std, snr_temp_std, snr_r_slope, snr_bg_margin,
                    npts_mean, npts_max, npts_std, npts_rnorm, maj, min_s, area, aspect, density, ori_vel_align,
                    wspd, wspd_std, accel_mag, radial_vel_spread, dop_geom_err, world_disp, straightness, lat_lon_ratio, bpm_prox,
                    age_f, hits_f, hit_rate, miss_max, pred_err_ema, ex_prob,
                    r_m, abs_az, z_mean, z_std,
                    mp_frac, brighter_dsnr, behind_score,
                    scene_zone, d_lat_c, dogma_occ, dogma_fol_frac, 1.0 if t.is_stationary else 0.0,
                ],
                dtype=np.float32,
            )

        return trks, out
