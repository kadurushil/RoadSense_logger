"""
========================================================================================
Stage 2A-2 & 2C: Road Corridor, BEV Zone Grid & Free-Space (`scene/road_corridor.py`)
========================================================================================

WHAT THIS FILE DOES:
  Builds the live curved ego road corridor (`x_center_m`, `x_left_wall_m`, `x_right_wall_m`),
  the 160x120 BEV `zone_grid` (`DRIVABLE_ROAD`, `ROAD_BOUNDARY`, `BEYOND_STRUCTURE`),
  and the Stage 2C obstacle-carved drivable free-space envelope (`x_left_free_m`,
  `x_right_free_m`, `drivable_length_m`, `blocked_by`).

HOW IT WORKS:
  1. Curved Centerline: Integrates yaw rate / ego speed into EMA curvature `kappa`,
     predicting parabolic `x_c(y) = -0.5*kappa*y^2` (<=30m) and tangent-linear (>30m).
  2. Delegates 5-class mask classification to `scene/structure_classifier.py`.
  3. Outward Free-Space Ray-Cast: Scans outward row-by-row from `+-2.2m` Hard Inner
     Gate to find live left/right boundaries (opens within 3 frames at intersections!).
  4. BEV Zone Prior: Marks wall bands as `ZONE_ROAD_BOUNDARY` and everything behind
     solid walls as `ZONE_BEYOND_STRUCTURE` (warped 50ms forward for Stage 1 & 2B).
  5. Stage 2C `compute_drivable_freespace`: Carves around shoulder obstacles, narrows
     for close side walls, and truncates `drivable_length_m` at in-path blockers
     (`DYNAMIC`, `STATIC`, `WALL`, `SQUEEZE`) while ignoring overhead gantries/foliage.

HOW THIS DIFFERS FROM / EXCELS OVER THE OLD ONBOARD TI TLV3 TRACKER:
  - Old tracker: had no road corridor, no curvature prediction, and no free-space
    drivable boundary estimation.
  - Custom tracker: provides a 20 Hz curved drivable envelope and BEV zone prior that
    blocks behind-wall ghosts while immediately opening at side alleys/intersections.

C++ MIRROR: `app/src/main/cpp/radar_perception_core/src/scene/road_corridor.cpp`
TUNING:     `tuning.py -> SceneAnalyzerTuning`
========================================================================================
"""

from __future__ import annotations

import math
from typing import List, Optional, Sequence, Tuple

import numpy as np

from ..data_models import (
    CLUTTER_BUILDING,
    CLUTTER_FOLIAGE,
    CLUTTER_GUARDRAIL,
    CLUTTER_OBJECT,
    EgoState,
    RoadCorridorState,
    TrackOutput,
    ZONE_BEYOND_STRUCTURE,
    ZONE_DRIVABLE_ROAD,
    ZONE_ROAD_BOUNDARY,
)
from ..profile import SceneStructureProfile
from ..tuning import DEFAULT_TUNING, SceneAnalyzerTuning
from .structure_classifier import StructureClassifier


class SceneStructureAnalyzer:
    """Zero-SciPy, flat-array BEV road corridor & architectural structure analyzer."""

    N_Y_BINS = 60
    HARD_INNER_GATE_M = 2.2

    def __init__(
        self,
        x_min: float = -30.0,
        y_min: float = 0.0,
        cell_size: float = 0.5,
        nx: int = 120,
        ny: int = 160,
        scene_profile: Optional[SceneStructureProfile] = None,
        tuning: Optional[SceneAnalyzerTuning] = None,
    ) -> None:
        self.X_MIN = float(x_min)
        self.Y_MIN = float(y_min)
        self.CELL_SIZE = float(cell_size)
        self.NX = int(nx)
        self.NY = int(ny)
        self.tuning = tuning or DEFAULT_TUNING.scene
        self.scene_profile: SceneStructureProfile = scene_profile or SceneStructureProfile.load_default()
        self.N_Y_BINS = int(self.tuning.n_y_bins)
        self.HARD_INNER_GATE_M = float(self.scene_profile.hard_inner_gate_m)

        self.classifier = StructureClassifier(
            x_min=self.X_MIN,
            y_min=self.Y_MIN,
            cell_size=self.CELL_SIZE,
            nx=self.NX,
            ny=self.NY,
            scene_profile=self.scene_profile,
            tuning=self.tuning,
        )

        self._y_bins = np.arange(1.0, self.N_Y_BINS + 1.0, 1.0, dtype=np.float32)
        self._kappa_ema: float = 0.0
        self._x_left_smooth = np.full(self.N_Y_BINS, np.nan, dtype=np.float32)
        self._x_right_smooth = np.full(self.N_Y_BINS, np.nan, dtype=np.float32)
        self._left_miss_cnt = np.zeros(self.N_Y_BINS, dtype=np.int32)
        self._right_miss_cnt = np.zeros(self.N_Y_BINS, dtype=np.int32)
        self._left_width_ema: float = self.tuning.corridor_width_init_m
        self._right_width_ema: float = self.tuning.corridor_width_init_m
        self._last_zone_grid = np.full((self.NY, self.NX), ZONE_DRIVABLE_ROAD, dtype=np.uint8)
        self._drivable_len_smooth: float = self.tuning.freespace_init_len_m

    def reset(self) -> None:
        t = self.tuning
        self._kappa_ema = 0.0
        self._x_left_smooth.fill(np.nan)
        self._x_right_smooth.fill(np.nan)
        self._left_miss_cnt.fill(0)
        self._right_miss_cnt.fill(0)
        self._left_width_ema = t.corridor_width_init_m
        self._right_width_ema = t.corridor_width_init_m
        self._last_zone_grid.fill(ZONE_DRIVABLE_ROAD)
        self._drivable_len_smooth = t.freespace_init_len_m
        self.classifier.reset()

    def get_warped_zone_grid(self, ego: EgoState) -> np.ndarray:
        """Returns the previous frame's zone_grid warped into the current sensor frame."""
        if ego.is_standstill or (
            abs(ego.delta_x_m) < 1e-4 and abs(ego.delta_y_m) < 1e-4 and abs(ego.delta_yaw_rad) < 1e-5
        ):
            return self._last_zone_grid

        xs = self.X_MIN + (np.arange(self.NX, dtype=np.float32) + 0.5) * self.CELL_SIZE
        ys = self.Y_MIN + (np.arange(self.NY, dtype=np.float32) + 0.5) * self.CELL_SIZE
        gx, gy = np.meshgrid(xs, ys)
        c = math.cos(ego.delta_yaw_rad)
        s = math.sin(ego.delta_yaw_rad)
        x_old = gx * c - gy * s + ego.delta_x_m
        y_old = gx * s + gy * c + ego.delta_y_m
        ix = np.rint((x_old - self.X_MIN) / self.CELL_SIZE - 0.5).astype(np.int32)
        iy = np.rint((y_old - self.Y_MIN) / self.CELL_SIZE - 0.5).astype(np.int32)
        valid = (ix >= 0) & (ix < self.NX) & (iy >= 0) & (iy < self.NY)
        ix_c = np.clip(ix, 0, self.NX - 1)
        iy_c = np.clip(iy, 0, self.NY - 1)
        return np.where(valid, self._last_zone_grid[iy_c, ix_c], ZONE_DRIVABLE_ROAD).astype(np.uint8)

    def analyze(
        self,
        obstacle_cand_mask: np.ndarray,
        log_odds: np.ndarray,
        hits: np.ndarray,
        snr_mean: np.ndarray,
        cell_class: np.ndarray,
        ego: EgoState,
        snr_var: Optional[np.ndarray] = None,
        foliage_mask: Optional[np.ndarray] = None,
    ) -> Tuple[np.ndarray, RoadCorridorState, List[float], List[float]]:
        """Classifies architectural structures and builds the dynamic curved road corridor."""
        t = self.tuning
        prof = self.scene_profile

        # 1. Curvature-predicted ego centerline x_c(y) (parabolic <=30m, tangent-linear >30m)
        ego_spd = math.hypot(ego.vx_right_mps, ego.vy_fwd_mps)
        if not ego.is_standstill and ego_spd >= t.curv_min_ego_spd_mps and abs(ego.yaw_rate_radps) >= t.curv_min_yaw_radps:
            raw_kappa = float(
                np.clip(
                    ego.yaw_rate_radps / max(ego_spd, t.curv_denom_min_spd_mps),
                    -t.curv_max_abs_kappa,
                    t.curv_max_abs_kappa,
                )
            )
            self._kappa_ema = t.curv_ema_alpha * raw_kappa + (1.0 - t.curv_ema_alpha) * self._kappa_ema
        else:
            self._kappa_ema *= t.curv_decay
            if abs(self._kappa_ema) < t.curv_zero_eps:
                self._kappa_ema = 0.0

        y_lin = t.curv_parabolic_max_y_m

        def _center_at_y(y_m: float) -> float:
            if y_m <= y_lin:
                return -0.5 * self._kappa_ema * (y_m * y_m)
            return -0.5 * self._kappa_ema * (y_lin * y_lin) - self._kappa_ema * y_lin * (y_m - y_lin)

        def _center_at_y_arr(y_arr: np.ndarray) -> np.ndarray:
            return np.where(
                y_arr <= y_lin,
                -0.5 * self._kappa_ema * (y_arr * y_arr),
                -0.5 * self._kappa_ema * (y_lin * y_lin) - self._kappa_ema * y_lin * (y_arr - y_lin),
            )

        x_center = _center_at_y_arr(self._y_bins).astype(np.float32)

        # 2. 5-class structural classification (delegated to StructureClassifier)
        (
            wall_mask,
            bldg_mask,
            foliage_curb_mask,
            _bright_pole_exempt,
            detected_structures,
            left_walls,
            right_walls,
        ) = self.classifier.classify(
            obstacle_cand_mask=obstacle_cand_mask,
            log_odds=log_odds,
            hits=hits,
            snr_mean=snr_mean,
            ego=ego,
            kappa_ema=self._kappa_ema,
            hard_inner_gate_m=self.HARD_INNER_GATE_M,
            center_at_y=_center_at_y,
            center_at_y_arr=_center_at_y_arr,
            snr_var=snr_var,
            foliage_mask=foliage_mask,
        )

        # Write semantic wall, building & foliage curb labels to cell_class
        if np.any(wall_mask):
            cell_class[wall_mask] = CLUTTER_GUARDRAIL
        if np.any(bldg_mask):
            cell_class[bldg_mask] = CLUTTER_BUILDING
        if np.any(foliage_curb_mask):
            cell_class[foliage_curb_mask] = CLUTTER_FOLIAGE

        struct_mask = wall_mask | bldg_mask
        outer_boundary_mask = struct_mask | foliage_curb_mask

        # 3. Row-by-row outward free-space ray-cast from curved centerline
        barrier_mask = outer_boundary_mask | ((log_odds >= t.raycast_barrier_lo) & (hits >= t.raycast_barrier_hits))
        x_left_inst = np.full(self.N_Y_BINS, np.nan, dtype=np.float32)
        x_right_inst = np.full(self.N_Y_BINS, np.nan, dtype=np.float32)
        left_solid = np.zeros(self.N_Y_BINS, dtype=bool)
        right_solid = np.zeros(self.N_Y_BINS, dtype=bool)

        for b_i in range(self.N_Y_BINS):
            y_m = float(self._y_bins[b_i])
            xc = float(x_center[b_i])
            iy0 = max(0, int((y_m - 0.5 - self.Y_MIN) / self.CELL_SIZE))
            iy1 = min(self.NY, iy0 + 2)
            if iy0 >= iy1:
                continue
            row_bar = np.any(barrier_mask[iy0:iy1, :], axis=0)
            row_struct = np.any(struct_mask[iy0:iy1, :], axis=0)

            ix_start_l = int(math.floor((xc - self.HARD_INNER_GATE_M - self.X_MIN) / self.CELL_SIZE))
            ix_start_r = int(math.ceil((xc + self.HARD_INNER_GATE_M - self.X_MIN) / self.CELL_SIZE))

            for ix in range(min(self.NX - 1, ix_start_l), -1, -1):
                if row_bar[ix]:
                    x_hit = self.X_MIN + (ix + 0.5) * self.CELL_SIZE
                    if abs(x_hit - xc) <= t.raycast_max_abs_x_m:
                        x_left_inst[b_i] = x_hit
                        left_solid[b_i] = bool(row_struct[ix] or (ix > 0 and row_struct[ix - 1]))
                    break

            for ix in range(max(0, ix_start_r), self.NX):
                if row_bar[ix]:
                    x_hit = self.X_MIN + (ix + 0.5) * self.CELL_SIZE
                    if abs(x_hit - xc) <= t.raycast_max_abs_x_m:
                        x_right_inst[b_i] = x_hit
                        right_solid[b_i] = bool(row_struct[ix] or (ix + 1 < self.NX and row_struct[ix + 1]))
                    break

            if math.isfinite(float(x_left_inst[b_i])):
                prev_l = float(self._x_left_smooth[b_i])
                if not math.isfinite(prev_l):
                    self._x_left_smooth[b_i] = x_left_inst[b_i]
                else:
                    alpha_l = t.raycast_pull_in_alpha if float(x_left_inst[b_i]) > prev_l else t.raycast_widen_alpha
                    self._x_left_smooth[b_i] = alpha_l * float(x_left_inst[b_i]) + (1.0 - alpha_l) * prev_l
                self._left_miss_cnt[b_i] = 0
            else:
                self._left_miss_cnt[b_i] += 1
                if self._left_miss_cnt[b_i] >= t.raycast_miss_open_frames:
                    self._x_left_smooth[b_i] = np.nan
                    left_solid[b_i] = False

            if math.isfinite(float(x_right_inst[b_i])):
                prev_r = float(self._x_right_smooth[b_i])
                if not math.isfinite(prev_r):
                    self._x_right_smooth[b_i] = x_right_inst[b_i]
                else:
                    alpha_r = t.raycast_pull_in_alpha if float(x_right_inst[b_i]) < prev_r else t.raycast_widen_alpha
                    self._x_right_smooth[b_i] = alpha_r * float(x_right_inst[b_i]) + (1.0 - alpha_r) * prev_r
                self._right_miss_cnt[b_i] = 0
            else:
                self._right_miss_cnt[b_i] += 1
                if self._right_miss_cnt[b_i] >= t.raycast_miss_open_frames:
                    self._x_right_smooth[b_i] = np.nan
                    right_solid[b_i] = False

        # 4. Build per-cell 2D BEV zone grid
        zone_grid = np.full((self.NY, self.NX), ZONE_DRIVABLE_ROAD, dtype=np.uint8)
        xs_row = self.X_MIN + (np.arange(self.NX, dtype=np.float32) + 0.5) * self.CELL_SIZE
        for b_i in range(self.N_Y_BINS):
            iy0 = max(0, int((float(self._y_bins[b_i]) - 0.5 - self.Y_MIN) / self.CELL_SIZE))
            iy1 = min(self.NY, iy0 + 2)
            if iy0 >= iy1:
                continue

            xl = float(self._x_left_smooth[b_i])
            if math.isfinite(xl) and left_solid[b_i]:
                bnd_l = (xs_row >= xl - t.zone_band_outer_m) & (xs_row <= xl + t.zone_band_inner_m)
                bey_l = xs_row < (xl - t.zone_band_outer_m)
                zone_grid[iy0:iy1, bnd_l] = ZONE_ROAD_BOUNDARY
                zone_grid[iy0:iy1, bey_l] = ZONE_BEYOND_STRUCTURE

            xr_w = float(self._x_right_smooth[b_i])
            if math.isfinite(xr_w) and right_solid[b_i]:
                bnd_r = (xs_row >= xr_w - t.zone_band_inner_m) & (xs_row <= xr_w + t.zone_band_outer_m)
                bey_r = xs_row > (xr_w + t.zone_band_outer_m)
                zone_grid[iy0:iy1, bnd_r] = ZONE_ROAD_BOUNDARY
                zone_grid[iy0:iy1, bey_r] = ZONE_BEYOND_STRUCTURE

        zone_grid[outer_boundary_mask & (zone_grid == ZONE_DRIVABLE_ROAD)] = ZONE_ROAD_BOUNDARY
        self._last_zone_grid = zone_grid

        cleaned_obs_mask = obstacle_cand_mask & (~outer_boundary_mask)

        # Independent left & right EMA-smoothed corridor widths
        w_max_bin = min(t.corridor_width_max_y_bin, self.N_Y_BINS)
        valid_l = [
            float(x_center[b_i] - self._x_left_smooth[b_i])
            for b_i in range(1, w_max_bin)
            if math.isfinite(float(self._x_left_smooth[b_i]))
        ]
        valid_r = [
            float(self._x_right_smooth[b_i] - x_center[b_i])
            for b_i in range(1, w_max_bin)
            if math.isfinite(float(self._x_right_smooth[b_i]))
        ]
        if len(valid_l) >= 2:
            raw_lw = float(np.clip(np.median(valid_l), prof.corridor_min_half_width_m, prof.corridor_max_half_width_m))
            self._left_width_ema = prof.corridor_ema_alpha * raw_lw + (1.0 - prof.corridor_ema_alpha) * self._left_width_ema
        if len(valid_r) >= 2:
            raw_rw = float(np.clip(np.median(valid_r), prof.corridor_min_half_width_m, prof.corridor_max_half_width_m))
            self._right_width_ema = prof.corridor_ema_alpha * raw_rw + (1.0 - prof.corridor_ema_alpha) * self._right_width_ema

        x_left_rail = np.where(
            np.isfinite(self._x_left_smooth),
            (x_center - self._left_width_ema).astype(np.float32),
            np.nan,
        ).astype(np.float32)
        x_right_rail = np.where(
            np.isfinite(self._x_right_smooth),
            (x_center + self._right_width_ema).astype(np.float32),
            np.nan,
        ).astype(np.float32)

        corridor = RoadCorridorState(
            y_bins_m=self._y_bins.copy(),
            x_center_m=x_center,
            x_left_wall_m=x_left_rail,
            x_right_wall_m=x_right_rail,
            left_solid_mask=left_solid,
            right_solid_mask=right_solid,
            zone_grid=zone_grid,
            structure_polylines=[],
            detected_structures=detected_structures,
        )
        return cleaned_obs_mask, corridor, left_walls, right_walls

    def compute_drivable_freespace(
        self,
        corridor: RoadCorridorState,
        tracks: Sequence[TrackOutput],
        log_odds: np.ndarray,
        hits: np.ndarray,
        cell_class: np.ndarray,
        xr: np.ndarray,
        yr: np.ndarray,
        ego: EgoState,
    ) -> None:
        """Refines `corridor` in-place with an obstacle-carved & horizon-limited free-space envelope."""
        t = self.tuning
        n_b = len(corridor.y_bins_m)
        if n_b == 0:
            return

        ego_half_w = t.freespace_ego_half_w_m
        min_pass_w = t.freespace_min_pass_w_m
        max_horizon_m = t.freespace_max_horizon_m
        edge_max = t.freespace_edge_max_abs_m

        # 1. Baseline smooth wall-bounded corridor edges
        left_offs = [
            float(corridor.x_left_wall_m[b_i] - corridor.x_center_m[b_i])
            for b_i in range(1, min(48, n_b))
            if math.isfinite(float(corridor.x_left_wall_m[b_i]))
        ]
        right_offs = [
            float(corridor.x_right_wall_m[b_i] - corridor.x_center_m[b_i])
            for b_i in range(1, min(48, n_b))
            if math.isfinite(float(corridor.x_right_wall_m[b_i]))
        ]
        default_l_off = float(np.clip(np.mean(left_offs), -edge_max, -2.1)) if len(left_offs) >= 2 else -t.freespace_default_half_w_m
        default_r_off = float(np.clip(np.mean(right_offs), 2.1, edge_max)) if len(right_offs) >= 2 else t.freespace_default_half_w_m

        xl_raw = np.empty(n_b, dtype=np.float64)
        xr_raw = np.empty(n_b, dtype=np.float64)
        for b_i in range(n_b):
            xc = float(corridor.x_center_m[b_i])
            xl_w = float(corridor.x_left_wall_m[b_i])
            xr_w = float(corridor.x_right_wall_m[b_i])
            xl_raw[b_i] = float(np.clip(xl_w, xc - edge_max, xc - ego_half_w)) if math.isfinite(xl_w) else (xc + default_l_off)
            xr_raw[b_i] = float(np.clip(xr_w, xc + ego_half_w, xc + edge_max)) if math.isfinite(xr_w) else (xc + default_r_off)

        xl_free = np.empty(n_b, dtype=np.float64)
        xr_free = np.empty(n_b, dtype=np.float64)
        for b_i in range(n_b):
            i0 = max(0, b_i - 2)
            i1 = min(n_b, b_i + 3)
            xl_free[b_i] = float(np.mean(xl_raw[i0:i1]))
            xr_free[b_i] = float(np.mean(xr_raw[i0:i1]))

        # 2. Visibility horizon on open road
        ego_spd = math.hypot(ego.vx_right_mps, ego.vy_fwd_mps)
        speed_horizon = float(np.clip(t.freespace_speed_horizon_base_m + t.freespace_speed_horizon_gain * ego_spd, t.freespace_speed_horizon_base_m, max_horizon_m))
        vis_reach = t.freespace_speed_horizon_base_m
        if yr.size > 0:
            in_fwd = (yr >= 2.0) & (yr <= max_horizon_m) & (np.abs(xr) <= 12.0)
            if np.any(in_fwd):
                vis_reach = max(vis_reach, float(np.percentile(yr[in_fwd], t.freespace_vis_percentile)) + t.freespace_vis_pad_m)
        for b_i in range(n_b - 1, 1, -1):
            if math.isfinite(float(corridor.x_left_wall_m[b_i])) or math.isfinite(float(corridor.x_right_wall_m[b_i])):
                vis_reach = max(vis_reach, float(corridor.y_bins_m[b_i]) + 3.0)
                break
        open_horizon_m = float(np.clip(min(max(speed_horizon, vis_reach), max_horizon_m), t.freespace_min_horizon_m, max_horizon_m))

        y_stop = open_horizon_m
        blocked_by = "OPEN"

        # 3. Direct occupancy-grid close side-wall narrowing + frontal blocker scan
        solid_occ = (
            (log_odds >= t.freespace_solid_occ_lo)
            & (hits >= t.freespace_solid_occ_hits)
            & ((cell_class == CLUTTER_OBJECT) | (cell_class == CLUTTER_GUARDRAIL) | (cell_class == CLUTTER_BUILDING))
        )
        side_wall_occ = (
            (log_odds >= t.freespace_solid_occ_lo)
            & (hits >= t.freespace_solid_occ_hits)
            & ((cell_class == CLUTTER_GUARDRAIL) | (cell_class == CLUTTER_BUILDING))
        )
        sw_scan = t.freespace_side_wall_scan_m
        for b_i in range(1, min(n_b, int(math.ceil(y_stop)))):
            y_m = float(corridor.y_bins_m[b_i])
            if y_m >= y_stop:
                break
            xc = float(corridor.x_center_m[b_i])
            iy0 = max(0, int((y_m - 0.5 - self.Y_MIN) / self.CELL_SIZE))
            iy1 = min(self.NY, iy0 + 2)
            if iy0 >= iy1:
                continue

            ix_l0 = max(0, int(math.floor((xc - sw_scan - self.X_MIN) / self.CELL_SIZE)))
            ix_l1 = min(self.NX, int(math.ceil((xc - ego_half_w - self.X_MIN) / self.CELL_SIZE)))
            if ix_l0 < ix_l1 and np.any(side_wall_occ[iy0:iy1, ix_l0:ix_l1]):
                cols_l = np.flatnonzero(np.any(side_wall_occ[iy0:iy1, ix_l0:ix_l1], axis=0))
                x_inner_l = self.X_MIN + (ix_l0 + int(cols_l[-1]) + 0.5) * self.CELL_SIZE + 0.25
                xl_free[b_i] = max(xl_free[b_i], min(xc - ego_half_w, x_inner_l))

            ix_r0 = max(0, int(math.floor((xc + ego_half_w - self.X_MIN) / self.CELL_SIZE)))
            ix_r1 = min(self.NX, int(math.ceil((xc + sw_scan - self.X_MIN) / self.CELL_SIZE)))
            if ix_r0 < ix_r1 and np.any(side_wall_occ[iy0:iy1, ix_r0:ix_r1]):
                cols_r = np.flatnonzero(np.any(side_wall_occ[iy0:iy1, ix_r0:ix_r1], axis=0))
                x_inner_r = self.X_MIN + (ix_r0 + int(cols_r[0]) + 0.5) * self.CELL_SIZE - 0.25
                xr_free[b_i] = min(xr_free[b_i], max(xc + ego_half_w, x_inner_r))

            ix0 = max(0, int(math.floor((xc - ego_half_w - self.X_MIN) / self.CELL_SIZE)))
            ix1 = min(self.NX, int(math.ceil((xc + ego_half_w - self.X_MIN) / self.CELL_SIZE)))
            if ix0 < ix1:
                patch = solid_occ[iy0:iy1, ix0:ix1]
                if int(np.sum(patch)) >= 2:
                    cls_patch = cell_class[iy0:iy1, ix0:ix1][patch]
                    has_road_obj = bool(np.any(cls_patch == CLUTTER_OBJECT))
                    cols_hit = np.flatnonzero(np.any(patch, axis=0))
                    xs_hit = self.X_MIN + (ix0 + cols_hit + 0.5) * self.CELL_SIZE
                    crosses_center = (cols_hit.size >= 3) or (
                        xs_hit.size >= 2 and float(np.min(xs_hit)) <= xc + 0.15 and float(np.max(xs_hit)) >= xc - 0.15
                    )
                    if has_road_obj or crosses_center:
                        y_cand = max(2.0, y_m - 1.0)
                        if y_cand < y_stop:
                            y_stop = y_cand
                            is_struct = bool(np.any((cls_patch == CLUTTER_GUARDRAIL) | (cls_patch == CLUTTER_BUILDING)))
                            blocked_by = "WALL" if (is_struct and not has_road_obj) else "STATIC"
                        break

        # 4. Confirmed Dynamic & Static Track Path Truncation + Lateral Shoulder Carving
        for trk in tracks:
            if not trk.is_confirmed_or_coasted:
                continue
            if trk.y < 1.5 or trk.y > max_horizon_m:
                continue
            hdg = math.radians(trk.orientation_deg)
            ch = abs(math.cos(hdg))
            sh = abs(math.sin(hdg))
            half_len_y = 0.5 * (trk.major_size * ch + trk.minor_size * sh)
            half_wid_x = 0.5 * (trk.major_size * sh + trk.minor_size * ch)

            y_near = max(2.0, trk.y - half_len_y - t.freespace_track_lon_pad_near_m)
            y_far = min(float(n_b), trk.y + half_len_y + t.freespace_track_lon_pad_far_m)
            obs_x_l = trk.x - half_wid_x - t.freespace_track_lat_pad_m
            obs_x_r = trk.x + half_wid_x + t.freespace_track_lat_pad_m

            b_ref = int(np.clip(round(trk.y) - 1, 0, n_b - 1))
            xc_t = float(corridor.x_center_m[b_ref])

            if (obs_x_l <= xc_t + ego_half_w) and (obs_x_r >= xc_t - ego_half_w):
                if y_near < y_stop:
                    y_stop = y_near
                    blocked_by = "DYNAMIC" if not trk.is_stationary else "STATIC"
            else:
                b0 = max(0, int(math.floor(y_near - t.freespace_taper_in_m)) - 1)
                b1 = min(n_b, int(math.ceil(y_far + t.freespace_taper_out_m)))
                for b_i in range(b0, b1):
                    yb = float(corridor.y_bins_m[b_i])
                    if yb < y_near:
                        w_tap = max(0.0, 1.0 - (y_near - yb) / t.freespace_taper_in_m)
                    elif yb > y_far:
                        w_tap = max(0.0, 1.0 - (yb - y_far) / t.freespace_taper_out_m)
                    else:
                        w_tap = 1.0
                    if w_tap <= 0.0:
                        continue
                    if obs_x_r < xc_t:
                        target_l = max(xl_free[b_i], obs_x_r)
                        xl_free[b_i] = xl_free[b_i] + w_tap * (target_l - xl_free[b_i])
                    elif obs_x_l > xc_t:
                        target_r = min(xr_free[b_i], obs_x_l)
                        xr_free[b_i] = xr_free[b_i] + w_tap * (target_r - xr_free[b_i])

        # 5. Pinch-point / squeeze check
        for b_i in range(1, min(n_b, int(math.ceil(y_stop)))):
            y_m = float(corridor.y_bins_m[b_i])
            if y_m >= y_stop:
                break
            if (xr_free[b_i] - xl_free[b_i]) < min_pass_w:
                y_cand = max(2.0, y_m - t.freespace_squeeze_back_m)
                if y_cand < y_stop:
                    y_stop = y_cand
                    blocked_by = "SQUEEZE"
                break

        # 6. Asymmetric temporal smoothing
        target_len = float(np.clip(y_stop, 2.0, max_horizon_m))
        alpha_len = t.freespace_shrink_alpha if target_len < self._drivable_len_smooth else t.freespace_expand_alpha
        self._drivable_len_smooth = alpha_len * target_len + (1.0 - alpha_len) * self._drivable_len_smooth

        corridor.x_left_free_m = xl_free.astype(np.float32)
        corridor.x_right_free_m = xr_free.astype(np.float32)
        corridor.drivable_length_m = float(self._drivable_len_smooth)
        corridor.blocked_by = blocked_by
