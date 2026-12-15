"""
Stage 2A: Ego-Compensated 2D Evidential Occupancy Grid & World-Anchored Static Objects (Plan #132).

Grid Geometry (1:1 Kotlin Phase 3 flat-array mirror):
  - X in [-30.0, +30.0] m -> NX = 120 cells @ 0.5 m
  - Y in [  0.0, +80.0] m -> NY = 160 cells @ 0.5 m
  - Total cells = 19,200 (fits cleanly in L2 cache on Samsung SM-M325F!)

Capabilities:
  1. Zero-drift standstill lock (skips warp entirely when ZUPT locked).
  2. Exact inverse rigid-body ego warp when moving.
  3. Per-cell running statistics: log-odds occupancy, excess SNR EMA + variance,
     inverse-variance weighted Z (<12 m), micro-Doppler RMS, and decayed hit count.
  4. Semantic cell classification: OVERHEAD_SIGN, FOLIAGE, GUARDRAIL, STATIC_OBSTACLE.
  5. 8-connected CCL extraction + world-anchored persistent IDs (10001+) + guardrail lines.
  6. Cross-Cell Motion Promotion hook for perpendicular zero-Doppler crossing targets.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np

from .profile import RadarSensorProfile
from .data_models import (
    CLUTTER_FOLIAGE,
    CLUTTER_GUARDRAIL,
    CLUTTER_NOISE,
    CLUTTER_OBJECT,
    CLUTTER_OVERHEAD_SIGN,
    MOTION_JITTER_AMBIGUOUS,
    MOTION_STATIC,
    MULTIPATH_NONE,
    STATIC_TID_START,
    TRACK_STATE_CONFIRMED,
    EgoState,
    OccupancyGridSnapshot,
    PointAnnotations,
    TrackOutput,
)


@dataclass
class _StaticTrackSlot:
    tid: int
    x: float
    y: float
    init_x_warped: float
    init_y_warped: float
    major_size: float
    minor_size: float
    orientation_deg: float
    excess_snr_mean: float
    age: int = 1
    hits: int = 1
    misses: int = 0
    promoted: bool = False


class StaticOccupancyGrid:
    """Scrolling 2D log-odds occupancy grid with semantic clutter filtering and static CCL tracker."""

    X_MIN = -30.0
    X_MAX = 30.0
    Y_MIN = 0.0
    Y_MAX = 80.0
    CELL_SIZE = 0.5
    NX = 120
    NY = 160

    def __init__(self, profile: RadarSensorProfile) -> None:
        self.profile = profile
        # Precomputed cell-center coordinate meshes for fast vectorized inverse ego warp
        xs = self.X_MIN + (np.arange(self.NX, dtype=np.float32) + 0.5) * self.CELL_SIZE
        ys = self.Y_MIN + (np.arange(self.NY, dtype=np.float32) + 0.5) * self.CELL_SIZE
        self._grid_x, self._grid_y = np.meshgrid(xs, ys)  # shape (NY, NX)
        self._ray_fracs = np.array([0.20, 0.35, 0.50, 0.65, 0.78, 0.88], dtype=np.float32)[:, None]

        # Contiguous (7, NY, NX) state tensor + scratch buffer -> single C-level gather on ego warp
        self._grid = np.zeros((7, self.NY, self.NX), dtype=np.float32)
        self._grid_tmp = np.zeros((7, self.NY, self.NX), dtype=np.float32)
        self._bind_grid_views()
        self.cell_class = np.full((self.NY, self.NX), CLUTTER_NOISE, dtype=np.uint8)

        self._static_tracks: List[_StaticTrackSlot] = []
        self._next_static_tid: int = STATIC_TID_START
        self.left_guardrail_x: float = float("nan")
        self.right_guardrail_x: float = float("nan")

    def _bind_grid_views(self) -> None:
        self.log_odds = self._grid[0]
        self.hits = self._grid[1]
        self.snr_mean = self._grid[2]
        self.snr_var = self._grid[3]
        self.z_w_sum = self._grid[4]
        self.z_val_sum = self._grid[5]
        self.micro_dop_sq = self._grid[6]

    def reset(self) -> None:
        self._grid.fill(0.0)
        self.cell_class.fill(CLUTTER_NOISE)
        self._static_tracks.clear()
        self._next_static_tid = STATIC_TID_START
        self.left_guardrail_x = float("nan")
        self.right_guardrail_x = float("nan")

    def get_mature_static_mask(self) -> np.ndarray:
        """Returns a 1-cell dilated boolean mask of confirmed static cells for BPM & leakage gating."""
        base = (self.log_odds >= 2.2) & (self.hits >= 2.5)
        if not np.any(base):
            return base
        dil = base.copy()
        dil[1:, :] |= base[:-1, :]
        dil[:-1, :] |= base[1:, :]
        dil[:, 1:] |= base[:, :-1]
        dil[:, :-1] |= base[:, 1:]
        return dil

    def _warp_grid(self, dx: float, dy: float, dyaw: float) -> None:
        """Inverse rigid-body warp from previous sensor frame into new sensor frame."""
        if abs(dx) < 1e-4 and abs(dy) < 1e-4 and abs(dyaw) < 1e-5:
            return
        c = math.cos(dyaw)
        s = math.sin(dyaw)
        # Inverse transform verified in Radar ISO (+X right, +Y fwd, +Z up, CCW left turn):
        # x_old = x_new*cos(dpsi) - y_new*sin(dpsi) + dx
        # y_old = x_new*sin(dpsi) + y_new*cos(dpsi) + dy
        x_old = self._grid_x * c - self._grid_y * s + dx
        y_old = self._grid_x * s + self._grid_y * c + dy

        fx = (x_old - self.X_MIN) / self.CELL_SIZE - 0.5
        fy = (y_old - self.Y_MIN) / self.CELL_SIZE - 0.5
        ix = np.rint(fx).astype(np.int32)
        iy = np.rint(fy).astype(np.int32)
        invalid = (ix < 0) | (ix >= self.NX) | (iy < 0) | (iy >= self.NY)
        ix_c = np.clip(ix, 0, self.NX - 1)
        iy_c = np.clip(iy, 0, self.NY - 1)
        flat_idx = (iy_c * self.NX + ix_c).ravel()

        src_flat = self._grid.reshape(7, -1)
        dst_flat = self._grid_tmp.reshape(7, -1)
        np.take(src_flat, flat_idx, axis=1, out=dst_flat)
        dst_flat[:, invalid.ravel()] = 0.0

        self._grid, self._grid_tmp = self._grid_tmp, self._grid
        self._bind_grid_views()

    def _warp_xy(self, x: float, y: float, dx: float, dy: float, dyaw: float) -> Tuple[float, float]:
        """Forward transform of a stationary world point from old sensor frame to new sensor frame."""
        c = math.cos(dyaw)
        s = math.sin(dyaw)
        rx = x - dx
        ry = y - dy
        return rx * c + ry * s, -rx * s + ry * c

    def update(
        self,
        xr: np.ndarray,
        yr: np.ndarray,
        zr: np.ndarray,
        annotations: PointAnnotations,
        ego: EgoState,
        dt_s: float,
        build_snapshot: bool = True,
    ) -> Tuple[List[TrackOutput], Optional[OccupancyGridSnapshot], List[Tuple[float, float, float, float]]]:
        """
        Updates the 2D static occupancy grid with static non-multipath points and extracts:
          1. World-anchored StaticObject TrackOutputs (IDs 10001+)
          2. OccupancyGridSnapshot for visualization / MCAP
          3. Cross-cell motion promotion candidates [(x, y, vx_est, vy_est), ...] for zero-Doppler VRUs
        Also populates `annotations.assigned_track_id` and `annotations.clutter_hint` for static points.
        """
        # 1. Ego-motion warp (skipped at ZUPT standstill for zero drift)
        if not ego.is_standstill:
            self._warp_grid(ego.delta_x_m, ego.delta_y_m, ego.delta_yaw_rad)
            for st in self._static_tracks:
                st.x, st.y = self._warp_xy(st.x, st.y, ego.delta_x_m, ego.delta_y_m, ego.delta_yaw_rad)
                st.init_x_warped, st.init_y_warped = self._warp_xy(
                    st.init_x_warped, st.init_y_warped, ego.delta_x_m, ego.delta_y_m, ego.delta_yaw_rad
                )

        # 2. Gentle temporal decay (faster on negative free-space, slower on confirmed obstacles)
        self.log_odds *= 0.965
        self.hits *= 0.97

        # 3. Select static/ambiguous non-multipath, non-noise points inside grid bounds
        static_mask = (
            ((annotations.motion_class == MOTION_STATIC) | (annotations.motion_class == MOTION_JITTER_AMBIGUOUS))
            & (annotations.multipath_flag == MULTIPATH_NONE)
            & (annotations.clutter_hint != CLUTTER_NOISE)
        )
        static_idx = np.flatnonzero(static_mask)

        # Map each static point to its cell for point ownership writeback
        pt_cell_map: Dict[Tuple[int, int], List[int]] = {}
        if static_idx.size > 0:
            sx = xr[static_idx].astype(np.float64)
            sy = yr[static_idx].astype(np.float64)
            sz = zr[static_idx].astype(np.float64)
            se = annotations.excess_snr_db[static_idx].astype(np.float64)
            zw = annotations.z_trust_weight[static_idx].astype(np.float64)
            wvr = annotations.world_vr_mps[static_idx].astype(np.float64)

            c_ix = np.floor((sx - self.X_MIN) / self.CELL_SIZE).astype(np.int32)
            c_iy = np.floor((sy - self.Y_MIN) / self.CELL_SIZE).astype(np.int32)
            in_grid = (c_ix >= 0) & (c_ix < self.NX) & (c_iy >= 0) & (c_iy < self.NY)

            # Free-space ray carving (6 samples along ray up to R - 1.5 m, vectorized)
            valid_ray = in_grid & (annotations.range_m[static_idx] >= 4.0)
            if np.any(valid_ray):
                rx = sx[valid_ray].astype(np.float32)[None, :]
                ry = sy[valid_ray].astype(np.float32)[None, :]
                fx_all = np.floor((rx * self._ray_fracs - self.X_MIN) * (1.0 / self.CELL_SIZE)).astype(np.int32)
                fy_all = np.floor((ry * self._ray_fracs - self.Y_MIN) * (1.0 / self.CELL_SIZE)).astype(np.int32)
                ok_f = (fx_all >= 0) & (fx_all < self.NX) & (fy_all >= 0) & (fy_all < self.NY)
                if np.any(ok_f):
                    self.log_odds[fy_all[ok_f], fx_all[ok_f]] -= 0.14

            # Occupied cell update
            for k in np.flatnonzero(in_grid):
                ix = int(c_ix[k])
                iy = int(c_iy[k])
                pt_global_i = int(static_idx[k])
                pt_cell_map.setdefault((iy, ix), []).append(pt_global_i)

                ex = float(se[k])
                l_hit = float(np.clip(1.45 + 0.14 * ex, 0.75, 2.8))
                self.log_odds[iy, ix] = min(8.0, float(self.log_odds[iy, ix]) + l_hit)
                h_prev = float(self.hits[iy, ix])
                self.hits[iy, ix] = min(50.0, h_prev + 1.0)

                if h_prev < 0.5:
                    self.snr_mean[iy, ix] = ex
                    self.snr_var[iy, ix] = 0.0
                    self.micro_dop_sq[iy, ix] = float(wvr[k] * wvr[k])
                else:
                    alpha = 0.25
                    diff = ex - float(self.snr_mean[iy, ix])
                    self.snr_mean[iy, ix] = float(self.snr_mean[iy, ix]) + alpha * diff
                    self.snr_var[iy, ix] = (1.0 - alpha) * float(self.snr_var[iy, ix]) + alpha * (diff * diff)
                    self.micro_dop_sq[iy, ix] = (1.0 - alpha) * float(self.micro_dop_sq[iy, ix]) + alpha * float(
                        wvr[k] * wvr[k]
                    )

                w_z = float(zw[k])
                if w_z > 0.05:
                    self.z_w_sum[iy, ix] = min(20.0, float(self.z_w_sum[iy, ix]) + w_z)
                    self.z_val_sum[iy, ix] = float(self.z_val_sum[iy, ix]) + w_z * float(sz[k])

        np.clip(self.log_odds, -3.0, 8.0, out=self.log_odds)

        # 4. Semantic Cell Classification
        self.cell_class.fill(CLUTTER_NOISE)
        occ_mask = (self.log_odds >= 2.0) & (self.hits >= 2.2)

        # Overhead sign / gantry (only when observed inside reliable Z range -> z_w_sum >= 1.2)
        z_mean_safe = np.divide(
            self.z_val_sum,
            np.maximum(self.z_w_sum, 1e-5),
        )
        overhead_mask = occ_mask & (self.z_w_sum >= 1.2) & (z_mean_safe >= self.profile.overhead_z_min_m)

        # Foliage clutter:
        #   (a) weak excess SNR + either high SNR speckle or micro-Doppler, OR
        #   (b) low/moderate SNR + simultaneous strong SNR speckle AND leaf micro-Doppler.
        # Scale micro-Doppler threshold slightly with ego speed because 0.474 m/s Doppler bin
        # quantization at highway speed causes ~0.3-0.5 m/s ripple on stationary metallic poles!
        ego_spd_mps = math.hypot(ego.vx_right_mps, ego.vy_fwd_mps)
        eff_micro_dop_min = max(self.profile.foliage_micro_doppler_min_mps, 0.25 + 0.04 * ego_spd_mps)
        micro_dop_rms = np.sqrt(np.maximum(self.micro_dop_sq, 0.0))
        high_speckle = self.snr_var >= self.profile.foliage_snr_var_min_db2
        high_micro_dop = micro_dop_rms >= eff_micro_dop_min
        foliage_mask = (
            occ_mask
            & (~overhead_mask)
            & (
                ((self.snr_mean <= self.profile.foliage_excess_snr_max_db) & (high_speckle | high_micro_dop))
                | ((self.snr_mean <= 3.5) & high_speckle & high_micro_dop)
            )
        )

        obstacle_cand_mask = occ_mask & (~overhead_mask) & (~foliage_mask)
        self.cell_class[overhead_mask] = CLUTTER_OVERHEAD_SIGN
        self.cell_class[foliage_mask] = CLUTTER_FOLIAGE
        self.cell_class[obstacle_cand_mask] = CLUTTER_OBJECT

        # 4B. Continuous Longitudinal Wall / Concrete Divider Detector (handles 1.5-3 m specular gaps!)
        # Radar returns discrete specular points along continuous roadside concrete walls & curbs.
        # Any lateral band (|x| >= 1.6 m, +-1 cell = 1.5 m wide) with >= 4 occupied cells spanning
        # >= 6.5 m longitudinally is a continuous wall/guardrail, NOT 6 separate static vehicles!
        left_walls: List[float] = []
        right_walls: List[float] = []
        col_counts = np.sum(obstacle_cand_mask, axis=0)
        wall_mask = np.zeros((self.NY, self.NX), dtype=bool)
        for ix in range(1, self.NX - 1):
            cx_band = self.X_MIN + (ix + 0.5) * self.CELL_SIZE
            if abs(cx_band) < 1.6 or abs(cx_band) > 15.0:
                continue
            band_cnt = int(col_counts[ix - 1] + col_counts[ix] + col_counts[ix + 1])
            if band_cnt < 4:
                continue
            ys_hit = np.flatnonzero(np.any(obstacle_cand_mask[:, ix - 1 : ix + 2], axis=1))
            if ys_hit.size >= 4:
                span_y_band = float(ys_hit[-1] - ys_hit[0]) * self.CELL_SIZE
                # Confirm it's a distributed wall (not one compact truck) via >= 6.5 m span
                if span_y_band >= 6.5:
                    wall_mask[:, ix - 1 : ix + 2] |= obstacle_cand_mask[:, ix - 1 : ix + 2]
                    if cx_band < 0.0:
                        left_walls.append(cx_band)
                    else:
                        right_walls.append(cx_band)

        # Preserve genuine isolated high-RCS metallic light poles (e.g. +5.5 dB excess SNR -> ~28-33 dB)
        # next to median barriers, without fragmenting distributed concrete guardrails.
        bright_pole_exempt = obstacle_cand_mask & (self.snr_mean >= 5.5) & (self.log_odds >= 5.0)
        wall_mask = wall_mask & (~bright_pole_exempt)

        if np.any(wall_mask):
            self.cell_class[wall_mask] = CLUTTER_GUARDRAIL
            obstacle_cand_mask = obstacle_cand_mask & (~wall_mask)

        # 5. Fast Gap-Bridging CCL over remaining obstacle candidate cells
        # Connects +-2 cells (+-1.0 m) longitudinally and +-1 cell (+-0.5 m) laterally so a
        # multi-meter parked car/auto merges into ONE clean static box instead of fragments.
        cand_coords = np.argwhere(obstacle_cand_mask)
        visited = np.zeros((self.NY, self.NX), dtype=bool)
        components: List[List[Tuple[int, int]]] = []

        for r_idx in range(cand_coords.shape[0]):
            sy_i, sx_i = int(cand_coords[r_idx, 0]), int(cand_coords[r_idx, 1])
            if visited[sy_i, sx_i]:
                continue
            comp: List[Tuple[int, int]] = []
            q: deque[Tuple[int, int]] = deque([(sy_i, sx_i)])
            visited[sy_i, sx_i] = True
            while q:
                cy, cx = q.popleft()
                comp.append((cy, cx))
                for dy_n in (-2, -1, 0, 1, 2):
                    ny = cy + dy_n
                    if ny < 0 or ny >= self.NY:
                        continue
                    for dx_n in (-1, 0, 1):
                        nx = cx + dx_n
                        if nx < 0 or nx >= self.NX:
                            continue
                        if not visited[ny, nx] and obstacle_cand_mask[ny, nx]:
                            visited[ny, nx] = True
                            q.append((ny, nx))
            components.append(comp)

        # 6. Separate Residual Guardrails from Static Obstacles
        obs_dets: List[Dict[str, object]] = []

        for comp in components:
            ys_c = np.array([self.Y_MIN + (cy + 0.5) * self.CELL_SIZE for cy, _ in comp], dtype=np.float64)
            xs_c = np.array([self.X_MIN + (cx + 0.5) * self.CELL_SIZE for _, cx in comp], dtype=np.float64)
            ws_c = np.array([max(0.1, float(self.log_odds[cy, cx])) for cy, cx in comp], dtype=np.float64)
            snrs_c = np.array([float(self.snr_mean[cy, cx]) for cy, cx in comp], dtype=np.float64)

            cx_m = float(np.sum(xs_c * ws_c) / np.sum(ws_c))
            cy_m = float(np.sum(ys_c * ws_c) / np.sum(ws_c))
            span_x = float(np.max(xs_c) - np.min(xs_c)) + self.CELL_SIZE
            span_y = float(np.max(ys_c) - np.min(ys_c)) + self.CELL_SIZE
            mean_ex_snr = float(np.mean(snrs_c))

            # Guardrail / roadside facade heuristic: elongated longitudinal ridge along road side
            if span_y >= 4.5 and span_x <= 2.6 and 2.2 <= abs(cx_m) <= 14.0:
                for cy_i, cx_i in comp:
                    self.cell_class[cy_i, cx_i] = CLUTTER_GUARDRAIL
                if cx_m < 0.0:
                    left_walls.append(cx_m)
                else:
                    right_walls.append(cx_m)
                continue

            # Keep full roadside infrastructure in the Occupancy Grid, but only promote
            # road-corridor + shoulder clusters with strong evidence into discrete Static Objects
            # (prevents distant compound walls/buildings at |x|>6.5m from flooding object tracks).
            max_lo = float(np.max(ws_c))
            if abs(cx_m) > 6.5 or max_lo < 2.6:
                continue

            # Filter isolated single-cell weak specks
            if len(comp) == 1 and mean_ex_snr < -1.5:
                cy_i, cx_i = comp[0]
                self.cell_class[cy_i, cx_i] = CLUTTER_NOISE
                continue

            # Collect constituent point indices from current frame
            comp_pts: List[int] = []
            for cell_key in comp:
                if cell_key in pt_cell_map:
                    comp_pts.extend(pt_cell_map[cell_key])

            obs_dets.append(
                {
                    "x": cx_m,
                    "y": cy_m,
                    "major": max(span_x, span_y, 0.8),
                    "minor": max(min(span_x, span_y), 0.6),
                    "ori": 0.0 if span_y >= span_x else 90.0,
                    "snr": mean_ex_snr,
                    "cells": comp,
                    "pts": comp_pts,
                }
            )

        # Update smoothed guardrail lateral lines
        if left_walls:
            lw = max(left_walls)  # closest left barrier
            self.left_guardrail_x = lw if not math.isfinite(self.left_guardrail_x) else 0.25 * lw + 0.75 * self.left_guardrail_x
        if right_walls:
            rw = min(right_walls)  # closest right barrier
            self.right_guardrail_x = rw if not math.isfinite(self.right_guardrail_x) else 0.25 * rw + 0.75 * self.right_guardrail_x

        # 7. World-Anchored Static Object ID Association + Cross-Cell Motion Promotion
        matched_det = [False] * len(obs_dets)
        promotions: List[Tuple[float, float, float, float]] = []
        active_outputs: List[TrackOutput] = []
        surviving: List[_StaticTrackSlot] = []

        for st in self._static_tracks:
            best_j = -1
            best_d = 2.25
            for j, det in enumerate(obs_dets):
                if matched_det[j]:
                    continue
                d = math.hypot(st.x - float(det["x"]), st.y - float(det["y"]))
                if d < best_d:
                    best_d = d
                    best_j = j

            if best_j >= 0:
                matched_det[best_j] = True
                det = obs_dets[best_j]
                st.x = 0.50 * float(det["x"]) + 0.50 * st.x
                st.y = 0.50 * float(det["y"]) + 0.50 * st.y
                st.major_size = 0.3 * float(det["major"]) + 0.7 * st.major_size
                st.minor_size = 0.3 * float(det["minor"]) + 0.7 * st.minor_size
                st.orientation_deg = float(det["ori"])
                st.excess_snr_mean = 0.3 * float(det["snr"]) + 0.7 * st.excess_snr_mean
                st.age += 1
                st.hits += 1
                st.misses = 0

                # Cross-Cell Motion Promotion check (perpendicular zero-Doppler crossing target!)
                if not st.promoted and st.age >= 5 and st.major_size < 3.5:
                    disp_x = st.x - st.init_x_warped
                    disp_y = st.y - st.init_y_warped
                    disp_total = math.hypot(disp_x, disp_y)
                    if disp_total >= 1.2:
                        elapsed = max(st.age * dt_s, 0.2)
                        promotions.append((st.x, st.y, disp_x / elapsed, disp_y / elapsed))
                        st.promoted = True

                # Write point ownership
                pts_list = det["pts"]  # type: ignore[assignment]
                for p_i in pts_list:
                    annotations.assigned_track_id[p_i] = st.tid
                    annotations.clutter_hint[p_i] = CLUTTER_OBJECT

                surviving.append(st)
                if st.hits >= 4:
                    conf = min(100, 45 + st.hits * 8)
                    active_outputs.append(
                        TrackOutput(
                            tid=st.tid,
                            x=st.x,
                            y=st.y,
                            vx=-ego.vx_right_mps,
                            vy=-ego.vy_fwd_mps,
                            ax=0.0,
                            ay=0.0,
                            major_size=st.major_size,
                            minor_size=st.minor_size,
                            orientation_deg=st.orientation_deg,
                            state=TRACK_STATE_CONFIRMED,
                            is_stationary=True,
                            existence_prob=min(0.99, 0.5 + 0.08 * st.hits),
                            confidence_pct=conf,
                            num_points=len(pts_list),
                            excess_snr_mean=st.excess_snr_mean,
                            class_hint="STATIC_OBSTACLE",
                            age_frames=st.age,
                            hits=st.hits,
                            misses=0,
                            point_indices=tuple(pts_list),
                        )
                    )
            else:
                st.misses += 1
                st.age += 1
                # Immediately drop if the underlying cell was reclassified as clutter (foliage/overhead/guardrail)
                g_ix = int(math.floor((st.x - self.X_MIN) / self.CELL_SIZE))
                g_iy = int(math.floor((st.y - self.Y_MIN) / self.CELL_SIZE))
                in_b = (0 <= g_ix < self.NX) and (0 <= g_iy < self.NY)
                reclassified_clutter = in_b and int(self.cell_class[g_iy, g_ix]) in (
                    CLUTTER_FOLIAGE,
                    CLUTTER_OVERHEAD_SIGN,
                    CLUTTER_GUARDRAIL,
                )
                max_miss = 8 if st.hits >= 4 else 2
                if (not reclassified_clutter) and st.misses <= max_miss and (abs(st.x) <= 7.5) and (1.0 <= st.y <= self.Y_MAX):
                    surviving.append(st)
                    # Coast already-confirmed static obstacles cleanly across momentary occlusions
                    if st.hits >= 4 and st.misses <= 4:
                        conf = max(40, min(95, 45 + st.hits * 8 - st.misses * 8))
                        active_outputs.append(
                            TrackOutput(
                                tid=st.tid,
                                x=st.x,
                                y=st.y,
                                vx=-ego.vx_right_mps,
                                vy=-ego.vy_fwd_mps,
                                ax=0.0,
                                ay=0.0,
                                major_size=st.major_size,
                                minor_size=st.minor_size,
                                orientation_deg=st.orientation_deg,
                                state=TRACK_STATE_CONFIRMED,
                                is_stationary=True,
                                existence_prob=max(0.45, min(0.95, 0.5 + 0.06 * st.hits - 0.08 * st.misses)),
                                confidence_pct=conf,
                                num_points=0,
                                excess_snr_mean=st.excess_snr_mean,
                                class_hint="STATIC_OBSTACLE",
                                age_frames=st.age,
                                hits=st.hits,
                                misses=st.misses,
                                point_indices=(),
                            )
                        )

        # Spawn new static track slots for unmatched obstacle components
        for j, det in enumerate(obs_dets):
            if matched_det[j] or len(surviving) >= 64:
                continue
            tid = self._next_static_tid
            self._next_static_tid += 1
            if self._next_static_tid > 19999:
                self._next_static_tid = STATIC_TID_START
            st = _StaticTrackSlot(
                tid=tid,
                x=float(det["x"]),
                y=float(det["y"]),
                init_x_warped=float(det["x"]),
                init_y_warped=float(det["y"]),
                major_size=float(det["major"]),
                minor_size=float(det["minor"]),
                orientation_deg=float(det["ori"]),
                excess_snr_mean=float(det["snr"]),
            )
            surviving.append(st)
            pts_list = det["pts"]  # type: ignore[assignment]
            for p_i in pts_list:
                annotations.assigned_track_id[p_i] = st.tid
                annotations.clutter_hint[p_i] = CLUTTER_OBJECT

        self._static_tracks = surviving

        # Write cell-level clutter hints (FOLIAGE, OVERHEAD_SIGN, GUARDRAIL) back to unassigned static points
        for (iy, ix), p_list in pt_cell_map.items():
            cc = int(self.cell_class[iy, ix])
            if cc in (CLUTTER_FOLIAGE, CLUTTER_OVERHEAD_SIGN, CLUTTER_GUARDRAIL):
                for p_i in p_list:
                    if annotations.assigned_track_id[p_i] < 0:
                        annotations.clutter_hint[p_i] = cc

        # Build occupancy probability snapshot only when requested (skips 19,200 exp() on strided frames)
        snap: Optional[OccupancyGridSnapshot] = None
        if build_snapshot:
            occ_prob = (1.0 / (1.0 + np.exp(-self.log_odds))).astype(np.float32)
            snap = OccupancyGridSnapshot(
                x_min_m=self.X_MIN,
                y_min_m=self.Y_MIN,
                cell_size_m=self.CELL_SIZE,
                nx=self.NX,
                ny=self.NY,
                occ_prob=occ_prob,
                cell_class=self.cell_class.copy(),
                left_guardrail_x=self.left_guardrail_x,
                right_guardrail_x=self.right_guardrail_x,
            )
        return active_outputs, snap, promotions
