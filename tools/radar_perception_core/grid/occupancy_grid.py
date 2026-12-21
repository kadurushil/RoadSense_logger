"""
========================================================================================
Stage 2A: Ego-Compensated 2D DOGMa Static Occupancy Grid (`grid/occupancy_grid.py`)
========================================================================================

WHAT THIS FILE DOES:
  Maintains a persistent, scrolling 2D evidential occupancy grid (120 x 160 cells @ 0.5 m,
  X in [-30, +30] m, Y in [0, +80] m, 19,200 cells) tracking static obstacles, overhead
  gantries, roadside foliage, guardrails, and buildings.

HOW IT WORKS:
  1. Ego-Warp: When moving, warps all 7 grid channels (`log_odds`, `hits`, `snr_mean`,
     `snr_var`, `z_w_sum`, `z_val_sum`, `micro_dop_sq`) via a single vectorized `np.take`
     gather. When ZUPT-locked at standstill, skips warping completely (0.00 m drift!).
  2. Dynamic-First Carve-Out: Clears stale `log_odds`/`hits` inside predicted moving D*
     track OBBs and blocks low-Doppler points inside moving D* OBBs from entering DOGMa.
  3. Free-Space Ray Carving & Cell Update: Carves 6 samples along each valid ray and
     accumulates SNR-weighted log-odds, Excess SNR variance, Z-trust elevation, and
     micro-Doppler RMS.
  4. Semantic Cell Masks: Classifies `CLUTTER_OVERHEAD_SIGN` (Z >= 3.85 m within 12 m),
     `CLUTTER_FOLIAGE` (low SNR + high speckle or micro-Doppler), and `CLUTTER_OBJECT`.
  5. Delegates 5-class structural scene analysis to `scene/road_corridor.py` and static
     CCL obstacle tracking (IDs 10001+) to `grid/static_tracker.py`.

HOW THIS DIFFERS FROM / EXCELS OVER THE OLD ONBOARD TI TLV3 TRACKER:
  - Old TI TLV3 tracker: stateless frame-to-frame clustering with NO static occupancy
    memory; stationary cars/poles/walls flickered in and out or were dropped when 1-2
    points dipped, and overhead gantries caused false in-lane braking targets.
  - Custom tracker: 20 Hz evidential DOGMa grid accumulates multi-frame persistence,
    eliminates overhead bridges via Z-trust, filters fluttering foliage, and anchors
    stationary vehicles at `0.00 m` drift during traffic-light stops.

C++ MIRROR: `app/src/main/cpp/radar_perception_core/src/grid/occupancy_grid.cpp`
TUNING:     `tuning.py -> OccupancyGridTuning`
========================================================================================
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Tuple

import numpy as np

from ..data_models import (
    CLUTTER_BUILDING,
    CLUTTER_FOLIAGE,
    CLUTTER_GUARDRAIL,
    CLUTTER_NOISE,
    CLUTTER_OBJECT,
    CLUTTER_OVERHEAD_SIGN,
    MOTION_JITTER_AMBIGUOUS,
    MOTION_STATIC,
    MULTIPATH_NONE,
    EgoState,
    OccupancyGridSnapshot,
    PointAnnotations,
    RoadCorridorState,
    TrackOutput,
)
from ..profile import RadarSensorProfile, SceneStructureProfile
from ..scene.road_corridor import SceneStructureAnalyzer
from ..tuning import DEFAULT_TUNING, OccupancyGridTuning, SceneAnalyzerTuning
from .static_tracker import StaticObjectTracker


class StaticOccupancyGrid:
    """Scrolling 2D log-odds occupancy grid with semantic clutter filtering and static CCL tracker."""

    X_MIN = -30.0
    X_MAX = 30.0
    Y_MIN = 0.0
    Y_MAX = 80.0
    CELL_SIZE = 0.5
    NX = 120
    NY = 160

    def __init__(
        self,
        profile: RadarSensorProfile,
        tuning: Optional[OccupancyGridTuning] = None,
        scene_tuning: Optional[SceneAnalyzerTuning] = None,
        scene_profile: Optional[SceneStructureProfile] = None,
    ) -> None:
        self.profile = profile
        self.tuning = tuning or DEFAULT_TUNING.grid
        t = self.tuning
        self.X_MIN = t.x_min_m
        self.X_MAX = t.x_max_m
        self.Y_MIN = t.y_min_m
        self.Y_MAX = t.y_max_m
        self.CELL_SIZE = t.cell_size_m
        self.NX = t.nx
        self.NY = t.ny

        xs = self.X_MIN + (np.arange(self.NX, dtype=np.float32) + 0.5) * self.CELL_SIZE
        ys = self.Y_MIN + (np.arange(self.NY, dtype=np.float32) + 0.5) * self.CELL_SIZE
        self._grid_x, self._grid_y = np.meshgrid(xs, ys)
        self._ray_fracs = np.array(t.ray_fracs, dtype=np.float32)[:, None]

        # Contiguous (7, NY, NX) state tensor + scratch buffer -> single C-level gather on ego warp
        self._grid = np.zeros((7, self.NY, self.NX), dtype=np.float32)
        self._grid_tmp = np.zeros((7, self.NY, self.NX), dtype=np.float32)
        self._bind_grid_views()
        self.cell_class = np.full((self.NY, self.NX), CLUTTER_NOISE, dtype=np.uint8)

        self.left_guardrail_x: float = float("nan")
        self.right_guardrail_x: float = float("nan")
        self.static_tracker = StaticObjectTracker(tuning=t)
        self.structure_analyzer = SceneStructureAnalyzer(
            x_min=self.X_MIN,
            y_min=self.Y_MIN,
            cell_size=self.CELL_SIZE,
            nx=self.NX,
            ny=self.NY,
            scene_profile=scene_profile,
            tuning=scene_tuning,
        )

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
        self.static_tracker.reset()
        self.left_guardrail_x = float("nan")
        self.right_guardrail_x = float("nan")
        self.structure_analyzer.reset()

    def get_warped_zone_grid(self, ego: EgoState) -> np.ndarray:
        """Returns previous frame's 160x120 BEV structural zone grid warped into current sensor frame."""
        return self.structure_analyzer.get_warped_zone_grid(ego)

    def get_mature_static_mask(self) -> np.ndarray:
        """Returns a 1-cell dilated boolean mask of confirmed static cells for BPM & leakage gating."""
        t = self.tuning
        base = (self.log_odds >= t.mature_log_odds) & (self.hits >= t.mature_hits)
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

    def _carve_dynamic_footprints(
        self,
        dynamic_footprints: List[Tuple[float, float, float, float, float]],
    ) -> None:
        t = self.tuning
        for d_px, d_py, d_maj, d_min, d_ori_deg in dynamic_footprints:
            hdg = math.radians(d_ori_deg)
            ux_h, uy_h = math.sin(hdg), math.cos(hdg)
            hl = 0.5 * max(d_maj, 1.4) + t.dyn_carve_pad_m
            hw = 0.5 * max(d_min, 1.0) + t.dyn_carve_pad_m
            r_bb = math.hypot(hl, hw)
            ix0 = max(0, int(math.floor((d_px - r_bb - self.X_MIN) / self.CELL_SIZE)))
            ix1 = min(self.NX - 1, int(math.ceil((d_px + r_bb - self.X_MIN) / self.CELL_SIZE)))
            iy0 = max(0, int(math.floor((d_py - r_bb - self.Y_MIN) / self.CELL_SIZE)))
            iy1 = min(self.NY - 1, int(math.ceil((d_py + r_bb - self.Y_MIN) / self.CELL_SIZE)))
            for iy in range(iy0, iy1 + 1):
                cy_m = self.Y_MIN + (iy + 0.5) * self.CELL_SIZE
                dy = cy_m - d_py
                for ix in range(ix0, ix1 + 1):
                    cx_m = self.X_MIN + (ix + 0.5) * self.CELL_SIZE
                    dx = cx_m - d_px
                    if abs(dx * ux_h + dy * uy_h) <= hl and abs(dx * uy_h - dy * ux_h) <= hw:
                        if self.log_odds[iy, ix] > 0.0:
                            self.log_odds[iy, ix] = 0.0
                        self.hits[iy, ix] *= t.dyn_carve_hits_mult

    def update(
        self,
        xr: np.ndarray,
        yr: np.ndarray,
        zr: np.ndarray,
        annotations: PointAnnotations,
        ego: EgoState,
        dt_s: float,
        build_snapshot: bool = True,
        dynamic_footprints: Optional[List[Tuple[float, float, float, float, float]]] = None,
    ) -> Tuple[List[TrackOutput], Optional[OccupancyGridSnapshot], List[Tuple[float, float, float, float]], RoadCorridorState]:
        t = self.tuning

        # 1. Ego-motion warp (skipped at ZUPT standstill for zero drift)
        if not ego.is_standstill:
            self._warp_grid(ego.delta_x_m, ego.delta_y_m, ego.delta_yaw_rad)
            self.static_tracker.warp_ego(ego)

        # 2. Temporal decay + Dynamic-First OBB carve-out
        self.log_odds *= t.decay_log_odds
        self.hits *= t.decay_hits
        if dynamic_footprints:
            self._carve_dynamic_footprints(dynamic_footprints)

        # 3. Select static/ambiguous points outside moving D* OBBs
        static_mask = (
            ((annotations.motion_class == MOTION_STATIC) | (annotations.motion_class == MOTION_JITTER_AMBIGUOUS))
            & (annotations.multipath_flag == MULTIPATH_NONE)
            & (annotations.clutter_hint != CLUTTER_NOISE)
        )
        if dynamic_footprints and np.any(static_mask):
            for d_px, d_py, d_maj, d_min, d_ori_deg in dynamic_footprints:
                hdg = math.radians(d_ori_deg)
                ux_h, uy_h = math.sin(hdg), math.cos(hdg)
                hl = 0.5 * max(d_maj, 1.4) + t.dyn_claim_pad_m
                hw = 0.5 * max(d_min, 1.0) + t.dyn_claim_pad_m
                dx = xr - d_px
                dy = yr - d_py
                in_obb = (np.abs(dx * ux_h + dy * uy_h) <= hl) & (np.abs(dx * uy_h - dy * ux_h) <= hw)
                static_mask &= ~in_obb
        static_idx = np.flatnonzero(static_mask)

        # Free-space ray carving & occupied cell running statistics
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

            valid_ray = in_grid & (annotations.range_m[static_idx] >= t.ray_carve_min_range_m)
            if np.any(valid_ray):
                rx = sx[valid_ray].astype(np.float32)[None, :]
                ry = sy[valid_ray].astype(np.float32)[None, :]
                fx_all = np.floor((rx * self._ray_fracs - self.X_MIN) * (1.0 / self.CELL_SIZE)).astype(np.int32)
                fy_all = np.floor((ry * self._ray_fracs - self.Y_MIN) * (1.0 / self.CELL_SIZE)).astype(np.int32)
                ok_f = (fx_all >= 0) & (fx_all < self.NX) & (fy_all >= 0) & (fy_all < self.NY)
                if np.any(ok_f):
                    self.log_odds[fy_all[ok_f], fx_all[ok_f]] -= t.ray_carve_delta_lo

            alpha = t.stat_ema_alpha
            for k in np.flatnonzero(in_grid):
                ix = int(c_ix[k])
                iy = int(c_iy[k])
                pt_global_i = int(static_idx[k])
                pt_cell_map.setdefault((iy, ix), []).append(pt_global_i)

                ex = float(se[k])
                l_hit = float(np.clip(t.hit_lo_base + t.hit_lo_snr_gain * ex, t.hit_lo_min, t.hit_lo_max))
                self.log_odds[iy, ix] = min(t.log_odds_max, float(self.log_odds[iy, ix]) + l_hit)
                h_prev = float(self.hits[iy, ix])
                self.hits[iy, ix] = min(t.hits_max, h_prev + 1.0)

                if h_prev < 0.5:
                    self.snr_mean[iy, ix] = ex
                    self.snr_var[iy, ix] = 0.0
                    self.micro_dop_sq[iy, ix] = float(wvr[k] * wvr[k])
                else:
                    diff = ex - float(self.snr_mean[iy, ix])
                    self.snr_mean[iy, ix] = float(self.snr_mean[iy, ix]) + alpha * diff
                    self.snr_var[iy, ix] = (1.0 - alpha) * float(self.snr_var[iy, ix]) + alpha * (diff * diff)
                    self.micro_dop_sq[iy, ix] = (1.0 - alpha) * float(self.micro_dop_sq[iy, ix]) + alpha * float(
                        wvr[k] * wvr[k]
                    )

                w_z = float(zw[k])
                if w_z > t.z_min_weight:
                    self.z_w_sum[iy, ix] = min(t.z_w_sum_max, float(self.z_w_sum[iy, ix]) + w_z)
                    self.z_val_sum[iy, ix] = float(self.z_val_sum[iy, ix]) + w_z * float(sz[k])

        np.clip(self.log_odds, t.log_odds_min, t.log_odds_max, out=self.log_odds)

        # 4. Semantic Cell Classification
        self.cell_class.fill(CLUTTER_NOISE)
        occ_mask = (self.log_odds >= t.occ_log_odds_min) & (self.hits >= t.occ_hits_min)
        z_mean_safe = np.divide(self.z_val_sum, np.maximum(self.z_w_sum, 1e-5))
        overhead_mask = occ_mask & (self.z_w_sum >= t.overhead_z_w_sum_min) & (z_mean_safe >= self.profile.overhead_z_min_m)

        ego_spd_mps = math.hypot(ego.vx_right_mps, ego.vy_fwd_mps)
        eff_micro_dop_min = max(
            self.profile.foliage_micro_doppler_min_mps,
            self.profile.foliage_micro_doppler_min_mps + t.foliage_micro_dop_ego_slope * ego_spd_mps,
        )
        micro_dop_rms = np.sqrt(np.maximum(self.micro_dop_sq, 0.0))
        high_speckle = self.snr_var >= self.profile.foliage_snr_var_min_db2
        high_micro_dop = micro_dop_rms >= eff_micro_dop_min
        foliage_mask = (
            occ_mask
            & (~overhead_mask)
            & (
                ((self.snr_mean <= self.profile.foliage_excess_snr_max_db) & (high_speckle | high_micro_dop))
                | ((self.snr_mean <= t.foliage_alt_snr_max_db) & high_speckle & high_micro_dop)
            )
        )

        obstacle_cand_mask = occ_mask & (~overhead_mask) & (~foliage_mask)
        self.cell_class[overhead_mask] = CLUTTER_OVERHEAD_SIGN
        self.cell_class[foliage_mask] = CLUTTER_FOLIAGE
        self.cell_class[obstacle_cand_mask] = CLUTTER_OBJECT

        # 4B. Structural Scene Analysis (Walls, Buildings, Foliage Curbs & Road Corridor)
        obstacle_cand_mask, road_corridor, left_walls, right_walls = self.structure_analyzer.analyze(
            obstacle_cand_mask=obstacle_cand_mask,
            log_odds=self.log_odds,
            hits=self.hits,
            snr_mean=self.snr_mean,
            cell_class=self.cell_class,
            ego=ego,
            snr_var=self.snr_var,
            foliage_mask=foliage_mask,
        )

        # 5-7. Static obstacle CCL, guardrail update, persistent S* tracking & VRU promotion
        active_outputs, promotions = self.static_tracker.update(
            obstacle_cand_mask=obstacle_cand_mask,
            log_odds=self.log_odds,
            hits=self.hits,
            snr_mean=self.snr_mean,
            cell_class=self.cell_class,
            road_corridor=road_corridor,
            hard_inner_gate_m=self.structure_analyzer.HARD_INNER_GATE_M,
            scene_profile=self.structure_analyzer.scene_profile,
            pt_cell_map=pt_cell_map,
            annotations=annotations,
            ego=ego,
            dt_s=dt_s,
            left_walls=left_walls,
            right_walls=right_walls,
        )

        # Update smoothed guardrail lateral lines
        ga = t.guardrail_ema_alpha
        if left_walls:
            lw = max(left_walls)
            self.left_guardrail_x = lw if not math.isfinite(self.left_guardrail_x) else ga * lw + (1.0 - ga) * self.left_guardrail_x
        if right_walls:
            rw = min(right_walls)
            self.right_guardrail_x = rw if not math.isfinite(self.right_guardrail_x) else ga * rw + (1.0 - ga) * self.right_guardrail_x

        # Write cell-level clutter hints back to unassigned static points
        for (iy, ix), p_list in pt_cell_map.items():
            cc = int(self.cell_class[iy, ix])
            if cc in (CLUTTER_FOLIAGE, CLUTTER_OVERHEAD_SIGN, CLUTTER_GUARDRAIL, CLUTTER_BUILDING):
                for p_i in p_list:
                    if annotations.assigned_track_id[p_i] < 0:
                        annotations.clutter_hint[p_i] = cc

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
        return active_outputs, snap, promotions, road_corridor
