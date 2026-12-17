"""
Stage 2A-2: Occupancy-Grid Free-Space Road Corridor & Structural Scene Prior (Plan #132B).

Replaces rigid vertical-only guardrail detection with:
  1. Isotropic 2D gap-bridging CCL + closed-form 2x2 PCA shape classification
     (CLUTTER_GUARDRAIL for straight/angled/curved walls, CLUTTER_BUILDING for
      large corners/facades, CLUTTER_OBJECT for road-corridor obstacles).
  2. Two-Tier Safety Gate (empirically calibrated against Vision-matched parked
     cars & trucks in session_20261209_172815):
       - Hard Inner Safety Gate: |x - x_center(y)| <= 2.2 m is ALWAYS protected as
         a road obstacle (never suppressed as a wall/building, protecting parked trucks).
       - Soft Dynamic Road-Boundary Gate: outward row-by-row free-space ray-cast from
         the curvature-predicted ego centerline x_c(y) = -0.5 * kappa * y^2 finds the
         live left/right wall boundaries x_left(y), x_right(y), opening immediately at
         intersections and side alleys.
  3. Per-cell BEV Zone Grid (ZONE_DRIVABLE_ROAD, ZONE_ROAD_BOUNDARY, ZONE_BEYOND_STRUCTURE)
     fed back to Stage 1 (PointPhysicsPreprocessor), Stage 2A (Static CCL), and
     Stage 2B (GtrackDynamicTracker).
"""

from __future__ import annotations

import math
from collections import deque
from typing import List, Optional, Sequence, Tuple

import numpy as np

from .data_models import (
    CLUTTER_BUILDING,
    CLUTTER_FOLIAGE,
    CLUTTER_GUARDRAIL,
    CLUTTER_OBJECT,
    EgoState,
    RoadCorridorState,
    SceneStructureDetection,
    TrackOutput,
    ZONE_BEYOND_STRUCTURE,
    ZONE_DRIVABLE_ROAD,
    ZONE_ROAD_BOUNDARY,
)
from .profile import SceneStructureProfile


class SceneStructureAnalyzer:
    """Zero-SciPy, flat-array BEV road corridor & architectural structure analyzer."""

    N_Y_BINS = 60          # 1.0 m .. 60.0 m at 1.0 m longitudinal resolution
    HARD_INNER_GATE_M = 2.2  # Always-active vehicle-width ego corridor guard

    def __init__(
        self,
        x_min: float = -30.0,
        y_min: float = 0.0,
        cell_size: float = 0.5,
        nx: int = 120,
        ny: int = 160,
        scene_profile: Optional[SceneStructureProfile] = None,
    ) -> None:
        self.X_MIN = float(x_min)
        self.Y_MIN = float(y_min)
        self.CELL_SIZE = float(cell_size)
        self.NX = int(nx)
        self.NY = int(ny)
        self.scene_profile: SceneStructureProfile = scene_profile or SceneStructureProfile.load_default()
        self.HARD_INNER_GATE_M = float(self.scene_profile.hard_inner_gate_m)

        self._y_bins = np.arange(1.0, self.N_Y_BINS + 1.0, 1.0, dtype=np.float32)
        self._kappa_ema: float = 0.0
        self._x_left_smooth = np.full(self.N_Y_BINS, np.nan, dtype=np.float32)
        self._x_right_smooth = np.full(self.N_Y_BINS, np.nan, dtype=np.float32)
        self._left_miss_cnt = np.zeros(self.N_Y_BINS, dtype=np.int32)
        self._right_miss_cnt = np.zeros(self.N_Y_BINS, dtype=np.int32)
        self._left_width_ema: float = 5.0
        self._right_width_ema: float = 5.0
        self._last_zone_grid = np.full((self.NY, self.NX), ZONE_DRIVABLE_ROAD, dtype=np.uint8)
        # Persistent structure ID tracker for zero-flicker WALL/BUILDING/FOLIAGE IDs ("W1", "B1", "F1", ...)
        self._prev_structs: List[Tuple[str, str, float, float]] = []  # (sid, label, cx_m, cy_m)
        self._next_wall_id: int = 1
        self._next_bldg_id: int = 1
        self._next_foliage_id: int = 1
        # Smoothed dynamic drivable free-space length (asymmetric EMA: fast shrink, smooth expand)
        self._drivable_len_smooth: float = 30.0

    def reset(self) -> None:
        self._kappa_ema = 0.0
        self._x_left_smooth.fill(np.nan)
        self._x_right_smooth.fill(np.nan)
        self._left_miss_cnt.fill(0)
        self._right_miss_cnt.fill(0)
        self._left_width_ema = 5.0
        self._right_width_ema = 5.0
        self._last_zone_grid.fill(ZONE_DRIVABLE_ROAD)
        self._prev_structs.clear()
        self._next_wall_id = 1
        self._next_bldg_id = 1
        self._next_foliage_id = 1
        self._drivable_len_smooth = 30.0

    def get_warped_zone_grid(self, ego: EgoState) -> np.ndarray:
        """Returns the previous frame's zone_grid warped into the current sensor frame (50ms prior)."""
        if ego.is_standstill or (abs(ego.delta_x_m) < 1e-4 and abs(ego.delta_y_m) < 1e-4 and abs(ego.delta_yaw_rad) < 1e-5):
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
        """
        Classifies architectural structures (walls, guardrails, buildings/corners) out of
        `obstacle_cand_mask`, builds the dynamic curved road corridor, and outputs:
          - updated `obstacle_cand_mask` (with walls/buildings removed, road obstacles & bright poles kept)
          - `RoadCorridorState` (including 160x120 `zone_grid` and Foxglove polylines)
          - `left_walls`, `right_walls` scalar summaries for legacy mirror-wall compatibility
        """
        # 1. Curvature-predicted ego centerline x_c(y) (parabolic <=30m, tangent-linear >30m)
        # In Radar ISO (+X right, +Y fwd, +yaw CCW left turn), a left turn bends road to -X.
        ego_spd = math.hypot(ego.vx_right_mps, ego.vy_fwd_mps)
        if not ego.is_standstill and ego_spd >= 2.0 and abs(ego.yaw_rate_radps) >= 0.04:
            raw_kappa = float(np.clip(ego.yaw_rate_radps / max(ego_spd, 4.5), -0.015, 0.015))
            self._kappa_ema = 0.15 * raw_kappa + 0.85 * self._kappa_ema
        else:
            self._kappa_ema *= 0.78
            if abs(self._kappa_ema) < 1e-4:
                self._kappa_ema = 0.0

        def _center_at_y(y_m: float) -> float:
            if y_m <= 30.0:
                return -0.5 * self._kappa_ema * (y_m * y_m)
            return -0.5 * self._kappa_ema * 900.0 - self._kappa_ema * 30.0 * (y_m - 30.0)

        def _center_at_y_arr(y_arr: np.ndarray) -> np.ndarray:
            return np.where(
                y_arr <= 30.0,
                -0.5 * self._kappa_ema * (y_arr * y_arr),
                -0.5 * self._kappa_ema * 900.0 - self._kappa_ema * 30.0 * (y_arr - 30.0),
            )

        x_center = _center_at_y_arr(self._y_bins).astype(np.float32)

        # 2. Mask-First Structural Classification (strict single-owner cell masks -> ZERO overlaps!)
        def _extract_ccl(mask: np.ndarray, dy_rad: int, dx_rad: int) -> List[List[Tuple[int, int]]]:
            coords = np.argwhere(mask)
            if coords.shape[0] == 0:
                return []
            vis = np.zeros((self.NY, self.NX), dtype=bool)
            out_comps: List[List[Tuple[int, int]]] = []
            for r_i in range(coords.shape[0]):
                sy_i, sx_i = int(coords[r_i, 0]), int(coords[r_i, 1])
                if vis[sy_i, sx_i]:
                    continue
                comp: List[Tuple[int, int]] = []
                q: deque[Tuple[int, int]] = deque([(sy_i, sx_i)])
                vis[sy_i, sx_i] = True
                while q:
                    cy, cx = q.popleft()
                    comp.append((cy, cx))
                    y0_n = max(0, cy - dy_rad)
                    y1_n = min(self.NY, cy + dy_rad + 1)
                    x0_n = max(0, cx - dx_rad)
                    x1_n = min(self.NX, cx + dx_rad + 1)
                    for ny_i in range(y0_n, y1_n):
                        for nx_i in range(x0_n, x1_n):
                            if not vis[ny_i, nx_i] and mask[ny_i, nx_i]:
                                vis[ny_i, nx_i] = True
                                q.append((ny_i, nx_i))
                out_comps.append(comp)
            return out_comps

        def _compute_pca(comp: List[Tuple[int, int]]):
            ys_c = np.array([self.Y_MIN + (cy + 0.5) * self.CELL_SIZE for cy, _ in comp], dtype=np.float64)
            xs_c = np.array([self.X_MIN + (cx + 0.5) * self.CELL_SIZE for _, cx in comp], dtype=np.float64)
            xc_line = _center_at_y_arr(ys_c)
            d_lat_signed = xs_c - xc_line
            min_d_center = float(np.min(np.abs(d_lat_signed)))
            cx_m = float(np.mean(xs_c))
            cy_m = float(np.mean(ys_c))
            dx = xs_c - cx_m
            dy = ys_c - cy_m
            cxx = float(np.mean(dx * dx)) + 0.04
            cyy = float(np.mean(dy * dy)) + 0.04
            cxy = float(np.mean(dx * dy))
            tr = cxx + cyy
            sq = math.sqrt(max(0.0, (cxx - cyy) ** 2 + 4.0 * cxy * cxy))
            l1 = max(0.04, 0.5 * (tr + sq))
            l2 = max(0.04, 0.5 * (tr - sq))
            eig_ratio = l1 / l2
            ang = 0.5 * math.atan2(2.0 * cxy, cxx - cyy)
            ca, sa = math.cos(ang), math.sin(ang)
            u_proj = dx * ca + dy * sa
            v_proj = -dx * sa + dy * ca
            l_maj = float(np.max(u_proj) - np.min(u_proj)) + self.CELL_SIZE
            l_min = float(np.max(v_proj) - np.min(v_proj)) + self.CELL_SIZE
            area_m2 = len(comp) * (self.CELL_SIZE * self.CELL_SIZE)
            return xs_c, ys_c, d_lat_signed, min_d_center, cx_m, cy_m, l_maj, l_min, ang, area_m2, eig_ratio

        prof = self.scene_profile

        def _behind_free_frac(cx_m: float, cy_m: float) -> float:
            """Samples the 1.5..3.5 m radial band behind (cx_m, cy_m) away from ego; <0.25 = solid shadow."""
            r_c = math.hypot(cx_m, cy_m)
            if r_c < 1.0:
                return 1.0
            ux, uy = cx_m / r_c, cy_m / r_c
            free_cnt = 0
            tot_cnt = 0
            for dr in (1.5, 2.0, 2.5, 3.0, 3.5):
                bx = cx_m + ux * dr
                by = cy_m + uy * dr
                bix = int(math.floor((bx - self.X_MIN) / self.CELL_SIZE))
                biy = int(math.floor((by - self.Y_MIN) / self.CELL_SIZE))
                if 0 <= bix < self.NX and 0 <= biy < self.NY:
                    tot_cnt += 1
                    if float(log_odds[biy, bix]) < -0.15:
                        free_cnt += 1
            return (free_cnt / tot_cnt) if tot_cnt > 0 else 0.0

        wall_mask = np.zeros((self.NY, self.NX), dtype=bool)
        bldg_mask = np.zeros((self.NY, self.NX), dtype=bool)
        foliage_curb_mask = np.zeros((self.NY, self.NX), dtype=bool)
        structure_polylines: List[Tuple[str, List[Tuple[float, float]]]] = []
        detected_structures: List[SceneStructureDetection] = []
        left_walls: List[float] = []
        right_walls: List[float] = []

        # Step 2A: Classify candidate isotropic CCL components into disjoint bldg_mask / wall_mask
        step2a_comps = _extract_ccl(obstacle_cand_mask, dy_rad=2, dx_rad=2)
        for comp in step2a_comps:
            if len(comp) < 4:
                continue
            xs_c, ys_c, d_lat_signed, min_d_center, cx_m, cy_m, l_maj, l_min, ang, area_m2, eig_ratio = _compute_pca(comp)
            if min_d_center <= self.HARD_INNER_GATE_M:
                continue
            # Local road tangent angle in Radar ISO (+X right, +Y fwd): tangent is (-kappa*y, 1) -> angle ~ pi/2
            road_ang = math.atan2(1.0, -self._kappa_ema * cy_m)
            raw_d_ang = abs(math.degrees(ang - road_ang)) % 180.0
            delta_road_ang_deg = min(raw_d_ang, 180.0 - raw_d_ang)
            comp_hits = float(np.mean([hits[cy_i, cx_i] for cy_i, cx_i in comp]))

            # Crossing-pedestrian wake guard (Scenario 7: W9404): block transverse decaying wakes near road center
            is_crossing_wake = (
                abs(cx_m) <= prof.wake_guard_max_abs_x_m
                and delta_road_ang_deg >= prof.wake_guard_min_angle_to_road_deg
                and comp_hits < 3.0
            )
            if is_crossing_wake:
                continue

            is_building = (min_d_center >= prof.bldg_min_d_center_m) and (
                (l_min >= prof.bldg_min_l_min_m and area_m2 >= prof.bldg_min_area_m2)
                or (l_maj >= prof.bldg_alt_l_maj_m and l_min >= prof.bldg_alt_l_min_m)
            )
            is_wall = (not is_building) and (min_d_center >= prof.wall_min_d_center_m) and (
                (l_maj >= prof.wall_min_l_maj_m and eig_ratio >= prof.wall_min_eig_ratio)
                or (l_maj >= prof.wall_alt_l_maj_m and l_min <= prof.wall_alt_max_l_min_m)
            )
            if is_building:
                for cy_i, cx_i in comp:
                    bldg_mask[cy_i, cx_i] = True
            elif is_wall:
                for cy_i, cx_i in comp:
                    wall_mask[cy_i, cx_i] = True

        # Step 2B: Longitudinal column-band wall mask ONLY (no emission inside sliding window!)
        non_bldg_cand = obstacle_cand_mask & (~bldg_mask)
        col_counts = np.sum(non_bldg_cand, axis=0)
        for ix in range(1, self.NX - 1):
            cx_band = self.X_MIN + (ix + 0.5) * self.CELL_SIZE
            if abs(cx_band) < self.HARD_INNER_GATE_M or abs(cx_band) > 16.0:
                continue
            if int(col_counts[ix - 1] + col_counts[ix] + col_counts[ix + 1]) < 4:
                continue
            ys_hit = np.flatnonzero(np.any(non_bldg_cand[:, ix - 1 : ix + 2], axis=1))
            if ys_hit.size >= 4:
                span_y_band = float(ys_hit[-1] - ys_hit[0]) * self.CELL_SIZE
                if span_y_band >= prof.wall_band_min_span_y_m:
                    for iy_h in ys_hit:
                        y_m = self.Y_MIN + (iy_h + 0.5) * self.CELL_SIZE
                        xc_y = _center_at_y(y_m)
                        for dx_col in (-1, 0, 1):
                            c_ix = ix + dx_col
                            if non_bldg_cand[iy_h, c_ix]:
                                x_m = self.X_MIN + (c_ix + 0.5) * self.CELL_SIZE
                                if abs(x_m - xc_y) > self.HARD_INNER_GATE_M:
                                    wall_mask[iy_h, c_ix] = True

        # Step 2B-2: Building Corner Absorption (Scenario 2: S11405)
        # Short/oblique corner stubs outside corner_min_d_center_m (3.8 m) adjacent to a WALL/BUILDING
        # with solid shadow behind them (behind_free_frac <= 0.25) are absorbed into bldg_mask.
        if np.any(wall_mask) or np.any(bldg_mask):
            solid_wb = wall_mask | bldg_mask
            r_cells = max(1, int(round(prof.corner_neighbor_radius_m / self.CELL_SIZE)))
            rem_outer = obstacle_cand_mask & (~solid_wb)
            for comp in _extract_ccl(rem_outer, dy_rad=2, dx_rad=2):
                if len(comp) < 2:
                    continue
                xs_c, ys_c, _, min_d_center, cx_m, cy_m, _, _, _, _, _ = _compute_pca(comp)
                if min_d_center < prof.corner_min_d_center_m:
                    continue
                comp_hits = float(np.mean([hits[cy_i, cx_i] for cy_i, cx_i in comp]))
                if comp_hits < prof.corner_min_hits:
                    continue
                # Check if adjacent to an existing wall/building within corner_neighbor_radius_m
                c_iy = int(np.clip(math.floor((cy_m - self.Y_MIN) / self.CELL_SIZE), 0, self.NY - 1))
                c_ix = int(np.clip(math.floor((cx_m - self.X_MIN) / self.CELL_SIZE), 0, self.NX - 1))
                y0_c = max(0, c_iy - r_cells)
                y1_c = min(self.NY, c_iy + r_cells + 1)
                x0_c = max(0, c_ix - r_cells)
                x1_c = min(self.NX, c_ix + r_cells + 1)
                if np.any(solid_wb[y0_c:y1_c, x0_c:x1_c]) and _behind_free_frac(cx_m, cy_m) <= prof.corner_max_behind_free_frac:
                    for cy_i, cx_i in comp:
                        bldg_mask[cy_i, cx_i] = True

        # Step 2C: Range-Adaptive Deterministic POLE_EXEMPT Rescue & Single-Owner Mutual Exclusion
        # Near (<12 m): strict snr>=6.8, lo>=5.2; Mid (>=12 m): snr>=7.5, lo>=3.8 (Scenario 3: S12134/S12193).
        ys_grid = (self.Y_MIN + (np.arange(self.NY, dtype=np.float32) + 0.5) * self.CELL_SIZE)[:, None]
        is_mid_range = ys_grid >= prof.pole_mid_range_start_m
        near_pole_cand = (
            wall_mask
            & (~bldg_mask)
            & (~is_mid_range)
            & (snr_mean >= prof.pole_near_snr_min_db)
            & (log_odds >= prof.pole_near_log_odds_min)
        )
        mid_pole_cand = (
            (wall_mask | obstacle_cand_mask)
            & (~bldg_mask)
            & is_mid_range
            & (snr_mean >= prof.pole_mid_snr_min_db)
            & (log_odds >= prof.pole_mid_log_odds_min)
        )
        base_pole_cand = near_pole_cand | mid_pole_cand
        if snr_var is not None:
            base_pole_cand = base_pole_cand & (snr_var < prof.pole_snr_var_max_db2)

        if np.any(base_pole_cand):
            # 1) Compactness in BOTH Y (+-1.5m) and X (+-1.0m): rejects extended bumpers & walls
            y_cnt = base_pole_cand.astype(np.int32).copy()
            for shift in (1, 2, 3):
                y_cnt[shift:, :] += base_pole_cand[:-shift, :]
                y_cnt[:-shift, :] += base_pole_cand[shift:, :]
            x_cnt = base_pole_cand.astype(np.int32).copy()
            for shift in (1, 2):
                x_cnt[:, shift:] += base_pole_cand[:, :-shift]
                x_cnt[:, :-shift] += base_pole_cand[:, shift:]
            compact_pole = base_pole_cand & (y_cnt <= 2) & (x_cnt <= 2)

            # 2) Attached wide body veto: if obstacle_cand_mask spans >=3 cells adjacent to peak, it's a car corner.
            non_wall_cand = obstacle_cand_mask & (~wall_mask) & (~bldg_mask)
            bright_pole_exempt = np.zeros_like(base_pole_cand)
            if np.any(compact_pole):
                for p_iy, p_ix in np.argwhere(compact_pole).tolist():
                    y0_w = max(0, p_iy - 5)
                    y1_w = min(self.NY, p_iy + 6)
                    x0_w = max(0, p_ix - 1)
                    x1_w = min(self.NX, p_ix + 2)
                    y0_b = max(0, p_iy - 3)
                    y1_b = min(self.NY, p_iy + 4)
                    if int(np.sum(non_wall_cand[y0_b:y1_b, x0_w:x1_w])) >= 3:
                        continue
                    nbr_wall = wall_mask[y0_w:y1_w, x0_w:x1_w] & (~base_pole_cand[y0_w:y1_w, x0_w:x1_w])
                    if np.any(nbr_wall):
                        nbr_snr = float(np.mean(snr_mean[y0_w:y1_w, x0_w:x1_w][nbr_wall]))
                        if float(snr_mean[p_iy, p_ix]) - nbr_snr < prof.pole_local_contrast_min_db:
                            continue
                    elif bool(wall_mask[p_iy, p_ix]) or not bool(is_mid_range[p_iy, 0]):
                        # If inside wall_mask (any range) or near range, require dimmer neighboring wall cells
                        # so a uniformly bright stone/metal wall endpoint never fragments into POLE_EXEMPT!
                        continue
                    bright_pole_exempt[p_iy, p_ix] = True
        else:
            bright_pole_exempt = base_pole_cand

        wall_mask = wall_mask & (~bldg_mask) & (~bright_pole_exempt)

        # Step 2C-2: Dedicated FOLIAGE_CURB Pass (Scenarios 1, 4, 5, 8 — un-blindfolds sparse trees!)
        # Runs strictly AFTER WALL/BUILDING and excludes wall_mask/bldg_mask + caps hits <= foliage_max_solid_hits
        # so a real solid masonry wall is NEVER misclassified as foliage (asymmetric safety rule).
        xs_grid = (self.X_MIN + (np.arange(self.NX, dtype=np.float32) + 0.5) * self.CELL_SIZE)[None, :]
        xc_grid = _center_at_y_arr(ys_grid)
        outer_gate_grid = np.abs(xs_grid - xc_grid) > prof.foliage_min_d_center_m
        soft_foliage = (
            (log_odds >= prof.foliage_min_log_odds)
            & (hits >= prof.foliage_min_hits)
            & (hits <= prof.foliage_max_solid_hits)
            & (snr_mean <= prof.foliage_max_excess_snr_db)
        )
        foliage_cand = soft_foliage if foliage_mask is None else (soft_foliage | foliage_mask)
        foliage_cand = foliage_cand & outer_gate_grid & (~bldg_mask) & (~wall_mask) & (~bright_pole_exempt)

        foliage_comps: List[List[Tuple[int, int]]] = []
        if np.any(foliage_cand):
            for comp in _extract_ccl(foliage_cand, dy_rad=prof.foliage_ccl_dy_rad, dx_rad=prof.foliage_ccl_dx_rad):
                if len(comp) < prof.foliage_min_cells:
                    continue
                ys_c = [self.Y_MIN + (cy + 0.5) * self.CELL_SIZE for cy, _ in comp]
                span_y = max(ys_c) - min(ys_c) + self.CELL_SIZE
                if span_y >= prof.foliage_min_span_y_m or len(comp) >= 6:
                    foliage_comps.append(comp)
                    for cy_i, cx_i in comp:
                        foliage_curb_mask[cy_i, cx_i] = True

        road_obj_mask = obstacle_cand_mask & (~bldg_mask) & (~wall_mask) & (~bright_pole_exempt) & (~foliage_curb_mask)

        # Step 2D: Extract ONE non-overlapping SceneStructureDetection per merged disjoint mask
        # Ego-warp previous frame's WALL/BUILDING centroids for persistent ID association
        warped_prev: List[Tuple[str, str, float, float]] = []
        c_w = math.cos(ego.delta_yaw_rad)
        s_w = math.sin(ego.delta_yaw_rad)
        for p_sid, p_lbl, px_old, py_old in self._prev_structs:
            if ego.is_standstill:
                wx, wy = px_old, py_old
            else:
                rx, ry = px_old - ego.delta_x_m, py_old - ego.delta_y_m
                wx, wy = rx * c_w + ry * s_w, -rx * s_w + ry * c_w
            warped_prev.append((p_sid, p_lbl, wx, wy))
        used_prev: set[str] = set()
        next_prev: List[Tuple[str, str, float, float]] = []

        def _assign_sid(lbl: str, cx_m: float, cy_m: float) -> str:
            best_sid = ""
            best_d = 4.5
            for p_sid, p_lbl, wx, wy in warped_prev:
                if p_lbl != lbl or p_sid in used_prev:
                    continue
                d = math.hypot(cx_m - wx, cy_m - wy)
                if d < best_d:
                    best_d = d
                    best_sid = p_sid
            if best_sid:
                used_prev.add(best_sid)
                next_prev.append((best_sid, lbl, cx_m, cy_m))
                return best_sid
            if lbl == "BUILDING":
                sid = f"B{self._next_bldg_id}"
                self._next_bldg_id += 1
            elif lbl == "FOLIAGE_CURB":
                sid = f"F{self._next_foliage_id}"
                self._next_foliage_id += 1
            else:
                sid = f"W{self._next_wall_id}"
                self._next_wall_id += 1
            next_prev.append((sid, lbl, cx_m, cy_m))
            return sid

        # 1) Buildings (strictly from bldg_mask)
        for comp in _extract_ccl(bldg_mask, dy_rad=2, dx_rad=2):
            if len(comp) < 4:
                continue
            xs_c, ys_c, d_lat_signed, min_d_center, cx_m, cy_m, l_maj, l_min, ang, area_m2, eig_ratio = _compute_pca(comp)
            sid = _assign_sid("BUILDING", cx_m, cy_m)
            detected_structures.append(
                SceneStructureDetection(
                    label="BUILDING",
                    cx_m=cx_m,
                    cy_m=cy_m,
                    l_maj_m=l_maj,
                    l_min_m=l_min,
                    angle_rad=ang,
                    area_m2=area_m2,
                    eig_ratio=eig_ratio,
                    min_d_center_m=min_d_center,
                    sid=sid,
                )
            )
            if float(np.mean(d_lat_signed)) < 0.0:
                left_walls.append(cx_m)
            else:
                right_walls.append(cx_m)

        # 2) Walls (strictly from wall_mask; +-4 rows = +-2.0m longitudinal bridge merges one physical wall into ONE box!)
        wall_comps = _extract_ccl(wall_mask, dy_rad=4, dx_rad=2)
        # 2D parallel-wall NMS / merge: merge same-side wall fragments overlapping longitudinally within 1.5 m laterally
        merged_wall_comps: List[List[Tuple[int, int]]] = []
        for comp in wall_comps:
            if len(comp) < 3:
                continue
            ys_c = [cy for cy, _ in comp]
            xs_c = [cx for _, cx in comp]
            y0_c, y1_c = min(ys_c), max(ys_c)
            xm_c = sum(xs_c) / len(xs_c)
            merged_into = False
            for m_comp in merged_wall_comps:
                mys = [cy for cy, _ in m_comp]
                mxs = [cx for _, cx in m_comp]
                my0, my1 = min(mys), max(mys)
                mxm = sum(mxs) / len(mxs)
                if abs(xm_c - mxm) <= 3.0 and (y0_c <= my1 + 5 and y1_c >= my0 - 5):
                    m_comp.extend(comp)
                    merged_into = True
                    break
            if not merged_into:
                merged_wall_comps.append(list(comp))

        for comp in merged_wall_comps:
            xs_c, ys_c, d_lat_signed, min_d_center, cx_m, cy_m, l_maj, l_min, ang, area_m2, eig_ratio = _compute_pca(comp)
            sid = _assign_sid("WALL", cx_m, cy_m)
            detected_structures.append(
                SceneStructureDetection(
                    label="WALL",
                    cx_m=cx_m,
                    cy_m=cy_m,
                    l_maj_m=l_maj,
                    l_min_m=l_min,
                    angle_rad=ang,
                    area_m2=area_m2,
                    eig_ratio=eig_ratio,
                    min_d_center_m=min_d_center,
                    sid=sid,
                )
            )
            if float(np.mean(d_lat_signed)) < 0.0:
                left_walls.append(cx_m)
            else:
                right_walls.append(cx_m)

        # 2B) Foliage Curbs (strictly from foliage_curb_mask -> persistent F1, F2, ...)
        for comp in foliage_comps:
            xs_c, ys_c, d_lat_signed, min_d_center, cx_m, cy_m, l_maj, l_min, ang, area_m2, eig_ratio = _compute_pca(comp)
            sid = _assign_sid("FOLIAGE_CURB", cx_m, cy_m)
            detected_structures.append(
                SceneStructureDetection(
                    label="FOLIAGE_CURB",
                    cx_m=cx_m,
                    cy_m=cy_m,
                    l_maj_m=l_maj,
                    l_min_m=l_min,
                    angle_rad=ang,
                    area_m2=area_m2,
                    eig_ratio=eig_ratio,
                    min_d_center_m=min_d_center,
                    sid=sid,
                )
            )

        self._prev_structs = next_prev

        # 3) Isolated Bright Metallic Poles (merged per pole cluster, 1 pillar per pole!)
        for comp in _extract_ccl(bright_pole_exempt, dy_rad=1, dx_rad=1):
            ys_c = [self.Y_MIN + (cy + 0.5) * self.CELL_SIZE for cy, _ in comp]
            xs_c = [self.X_MIN + (cx + 0.5) * self.CELL_SIZE for _, cx in comp]
            px_m = float(sum(xs_c) / len(xs_c))
            py_m = float(sum(ys_c) / len(ys_c))
            detected_structures.append(
                SceneStructureDetection(
                    label="POLE_EXEMPT",
                    cx_m=px_m,
                    cy_m=py_m,
                    l_maj_m=0.8,
                    l_min_m=0.8,
                    angle_rad=0.0,
                    area_m2=len(comp) * (self.CELL_SIZE * self.CELL_SIZE),
                    eig_ratio=1.0,
                    min_d_center_m=abs(px_m - _center_at_y(py_m)),
                )
            )

        # 4) Disjoint Road Objects & Hard-Guarded Shoulder Vehicles (strictly from road_obj_mask)
        for comp in _extract_ccl(road_obj_mask, dy_rad=2, dx_rad=2):
            if len(comp) < 4:
                continue
            xs_c, ys_c, d_lat_signed, min_d_center, cx_m, cy_m, l_maj, l_min, ang, area_m2, eig_ratio = _compute_pca(comp)
            lbl = "HARD_GUARD" if min_d_center <= self.HARD_INNER_GATE_M else "ROAD_OBJECT"
            detected_structures.append(
                SceneStructureDetection(
                    label=lbl,
                    cx_m=cx_m,
                    cy_m=cy_m,
                    l_maj_m=l_maj,
                    l_min_m=l_min,
                    angle_rad=ang,
                    area_m2=area_m2,
                    eig_ratio=eig_ratio,
                    min_d_center_m=min_d_center,
                )
            )

        # 4B) Oriented-Box Overlap / Containment Guard:
        # Even with disjoint cell masks, wide CCL bridging can make a WALL/BUILDING/FOLIAGE_CURB
        # PCA box span across a ROAD_OBJECT or another structure. Deduplicate overlapping boxes
        # by priority: HARD_GUARD > BUILDING > WALL > ROAD_OBJECT > FOLIAGE_CURB (POLE_EXEMPT never suppressed).
        _PRIO = {
            "HARD_GUARD": 5,
            "BUILDING": 4,
            "WALL": 3,
            "ROAD_OBJECT": 2,
            "FOLIAGE_CURB": 1,
        }

        def _point_in_obb(px: float, py: float, box: SceneStructureDetection, pad: float = 0.25) -> bool:
            dx = px - box.cx_m
            dy = py - box.cy_m
            ca, sa = math.cos(box.angle_rad), math.sin(box.angle_rad)
            u = abs(dx * ca + dy * sa)
            v = abs(-dx * sa + dy * ca)
            return (u <= 0.5 * box.l_maj_m + pad) and (v <= 0.5 * box.l_min_m + pad)

        def _boxes_overlap(a: SceneStructureDetection, b: SceneStructureDetection) -> bool:
            if _point_in_obb(b.cx_m, b.cy_m, a) or _point_in_obb(a.cx_m, a.cy_m, b):
                return True
            # Also check endpoints along major axis of the smaller box
            ca, sa = math.cos(b.angle_rad), math.sin(b.angle_rad)
            hu = 0.35 * b.l_maj_m
            return (
                _point_in_obb(b.cx_m + hu * ca, b.cy_m + hu * sa, a, pad=0.0)
                and _point_in_obb(b.cx_m - hu * ca, b.cy_m - hu * sa, a, pad=0.0)
            )

        poles_keep = [s for s in detected_structures if s.label == "POLE_EXEMPT"]
        non_poles = sorted(
            [s for s in detected_structures if s.label != "POLE_EXEMPT"],
            key=lambda s: (_PRIO.get(s.label, 0), s.area_m2),
            reverse=True,
        )
        kept_non_poles: List[SceneStructureDetection] = []
        for cand in non_poles:
            if any(_boxes_overlap(k, cand) for k in kept_non_poles):
                continue
            kept_non_poles.append(cand)
        detected_structures = kept_non_poles + poles_keep

        # Write semantic wall, building & foliage curb labels to cell_class
        if np.any(wall_mask):
            cell_class[wall_mask] = CLUTTER_GUARDRAIL
        if np.any(bldg_mask):
            cell_class[bldg_mask] = CLUTTER_BUILDING
        if np.any(foliage_curb_mask):
            cell_class[foliage_curb_mask] = CLUTTER_FOLIAGE

        struct_mask = wall_mask | bldg_mask
        outer_boundary_mask = struct_mask | foliage_curb_mask

        # 4. Row-by-Row Outward Free-Space Ray-Cast from Curved Centerline -> Dynamic Road Corridor
        # A cell counts as a road boundary if it is a classified WALL/BUILDING/FOLIAGE_CURB OR a mature
        # outer barrier (log_odds >= 2.8, hits >= 3.0) outside the Hard Inner Safety Gate.
        barrier_mask = outer_boundary_mask | ((log_odds >= 2.8) & (hits >= 3.0))
        x_left_inst = np.full(self.N_Y_BINS, np.nan, dtype=np.float32)
        x_right_inst = np.full(self.N_Y_BINS, np.nan, dtype=np.float32)
        left_solid = np.zeros(self.N_Y_BINS, dtype=bool)
        right_solid = np.zeros(self.N_Y_BINS, dtype=bool)

        for b_i in range(self.N_Y_BINS):
            y_m = float(self._y_bins[b_i])
            xc = float(x_center[b_i])
            iy0 = max(0, int((y_m - 0.5 - self.Y_MIN) / self.CELL_SIZE))
            iy1 = min(self.NY, iy0 + 2)  # 1.0 m bin spans 2 grid rows (0.5 m each)
            if iy0 >= iy1:
                continue
            row_bar = np.any(barrier_mask[iy0:iy1, :], axis=0)
            row_struct = np.any(struct_mask[iy0:iy1, :], axis=0)

            # Start scanning outward strictly past the Hard Inner Safety Gate (+-2.2 m)
            ix_start_l = int(math.floor((xc - self.HARD_INNER_GATE_M - self.X_MIN) / self.CELL_SIZE))
            ix_start_r = int(math.ceil((xc + self.HARD_INNER_GATE_M - self.X_MIN) / self.CELL_SIZE))

            # Scan LEFT (decreasing ix)
            for ix in range(min(self.NX - 1, ix_start_l), -1, -1):
                if row_bar[ix]:
                    x_hit = self.X_MIN + (ix + 0.5) * self.CELL_SIZE
                    if abs(x_hit - xc) <= 18.0:
                        x_left_inst[b_i] = x_hit
                        left_solid[b_i] = bool(row_struct[ix] or (ix > 0 and row_struct[ix - 1]))
                    break

            # Scan RIGHT (increasing ix)
            for ix in range(max(0, ix_start_r), self.NX):
                if row_bar[ix]:
                    x_hit = self.X_MIN + (ix + 0.5) * self.CELL_SIZE
                    if abs(x_hit - xc) <= 18.0:
                        x_right_inst[b_i] = x_hit
                        right_solid[b_i] = bool(row_struct[ix] or (ix + 1 < self.NX and row_struct[ix + 1]))
                    break

            # Asymmetric temporal smoothing (fast pull-in on closer walls, gentle open on intersections)
            if math.isfinite(float(x_left_inst[b_i])):
                prev_l = float(self._x_left_smooth[b_i])
                if not math.isfinite(prev_l):
                    self._x_left_smooth[b_i] = x_left_inst[b_i]
                else:
                    # Closer wall (larger x_left, closer to xc) pulls in faster (0.55) than widening (0.25)
                    alpha_l = 0.55 if float(x_left_inst[b_i]) > prev_l else 0.25
                    self._x_left_smooth[b_i] = alpha_l * float(x_left_inst[b_i]) + (1.0 - alpha_l) * prev_l
                self._left_miss_cnt[b_i] = 0
            else:
                self._left_miss_cnt[b_i] += 1
                # Open cleanly after 3 missed frames (~0.15s) so intersections/alleys open immediately!
                if self._left_miss_cnt[b_i] >= 3:
                    self._x_left_smooth[b_i] = np.nan
                    left_solid[b_i] = False

            if math.isfinite(float(x_right_inst[b_i])):
                prev_r = float(self._x_right_smooth[b_i])
                if not math.isfinite(prev_r):
                    self._x_right_smooth[b_i] = x_right_inst[b_i]
                else:
                    alpha_r = 0.55 if float(x_right_inst[b_i]) < prev_r else 0.25
                    self._x_right_smooth[b_i] = alpha_r * float(x_right_inst[b_i]) + (1.0 - alpha_r) * prev_r
                self._right_miss_cnt[b_i] = 0
            else:
                self._right_miss_cnt[b_i] += 1
                if self._right_miss_cnt[b_i] >= 3:
                    self._x_right_smooth[b_i] = np.nan
                    right_solid[b_i] = False

        # 5. Build Per-Cell 2D BEV Zone Grid (strictly row-by-row behind confirmed solid structures!)
        zone_grid = np.full((self.NY, self.NX), ZONE_DRIVABLE_ROAD, dtype=np.uint8)
        xs_row = self.X_MIN + (np.arange(self.NX, dtype=np.float32) + 0.5) * self.CELL_SIZE

        for b_i in range(self.N_Y_BINS):
            iy0 = max(0, int((float(self._y_bins[b_i]) - 0.5 - self.Y_MIN) / self.CELL_SIZE))
            iy1 = min(self.NY, iy0 + 2)
            if iy0 >= iy1:
                continue

            xl = float(self._x_left_smooth[b_i])
            if math.isfinite(xl) and left_solid[b_i]:
                bnd_l = (xs_row >= xl - 1.2) & (xs_row <= xl + 1.0)
                bey_l = xs_row < (xl - 1.2)
                zone_grid[iy0:iy1, bnd_l] = ZONE_ROAD_BOUNDARY
                zone_grid[iy0:iy1, bey_l] = ZONE_BEYOND_STRUCTURE

            xr_w = float(self._x_right_smooth[b_i])
            if math.isfinite(xr_w) and right_solid[b_i]:
                bnd_r = (xs_row >= xr_w - 1.0) & (xs_row <= xr_w + 1.2)
                bey_r = xs_row > (xr_w + 1.2)
                zone_grid[iy0:iy1, bnd_r] = ZONE_ROAD_BOUNDARY
                zone_grid[iy0:iy1, bey_r] = ZONE_BEYOND_STRUCTURE

        # Any explicit WALL/BUILDING/FOLIAGE_CURB cell is always at least ZONE_ROAD_BOUNDARY
        zone_grid[outer_boundary_mask & (zone_grid == ZONE_DRIVABLE_ROAD)] = ZONE_ROAD_BOUNDARY
        self._last_zone_grid = zone_grid

        # Remove classified WALL, BUILDING & FOLIAGE_CURB cells from obstacle_cand_mask (keeping road obstacles & bright poles)
        cleaned_obs_mask = obstacle_cand_mask & (~outer_boundary_mask)

        # Independent Left & Right EMA-smoothed corridor widths clamped to [2.2 m, 10.0 m]
        # (smooth asymmetric rails without jagged per-row edges)
        valid_l = [
            float(x_center[b_i] - self._x_left_smooth[b_i])
            for b_i in range(1, min(45, self.N_Y_BINS))
            if math.isfinite(float(self._x_left_smooth[b_i]))
        ]
        valid_r = [
            float(self._x_right_smooth[b_i] - x_center[b_i])
            for b_i in range(1, min(45, self.N_Y_BINS))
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
            structure_polylines=structure_polylines,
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
        """
        Refines `corridor` in-place with an obstacle-carved & horizon-limited drivable free-space envelope:
          1. Starts from smooth wall-bounded curved boundaries `x_left_free_m`, `x_right_free_m`.
          2. Shoulder vehicles/static obstacles carve inward cleanly around their lateral edge (preserving
             passable lanes); pinch-points narrower than `MIN_PASSABLE_WIDTH_M` (2.3 m) truncate ahead.
          3. In-path dynamic/static tracks or solid frontal walls/dead-ends truncate `drivable_length_m`
             right at their near bumper/face (`blocked_by` = DYNAMIC / STATIC / WALL / SQUEEZE).
          4. On open roads, adapts lookahead smoothly to radar visibility & ego speed (`[18..55 m]`),
             with asymmetric temporal EMA (fast shrink 0.65 on obstacles, smooth expand 0.18 when clear).
        """
        n_b = len(corridor.y_bins_m)
        if n_b == 0:
            return

        ego_half_w = 0.85       # Narrow-first ego center-path half-width (1.70 m tube)
        min_pass_w = 1.70       # Minimum passable width (2 * 0.85 m) before truncating ahead
        max_horizon_m = 55.0

        # 1. Smooth baseline wall-bounded corridor edges relative to curved centerline x_c(y)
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
        default_l_off = float(np.clip(np.mean(left_offs), -9.5, -2.1)) if len(left_offs) >= 2 else -4.5
        default_r_off = float(np.clip(np.mean(right_offs), 2.1, 9.5)) if len(right_offs) >= 2 else 4.5

        xl_raw = np.empty(n_b, dtype=np.float64)
        xr_raw = np.empty(n_b, dtype=np.float64)
        for b_i in range(n_b):
            xc = float(corridor.x_center_m[b_i])
            xl_w = float(corridor.x_left_wall_m[b_i])
            xr_w = float(corridor.x_right_wall_m[b_i])
            xl_raw[b_i] = float(np.clip(xl_w, xc - 9.5, xc - ego_half_w)) if math.isfinite(xl_w) else (xc + default_l_off)
            xr_raw[b_i] = float(np.clip(xr_w, xc + ego_half_w, xc + 9.5)) if math.isfinite(xr_w) else (xc + default_r_off)

        # Gentle 5-tap longitudinal smooth on baseline wall edges
        xl_free = np.empty(n_b, dtype=np.float64)
        xr_free = np.empty(n_b, dtype=np.float64)
        for b_i in range(n_b):
            i0 = max(0, b_i - 2)
            i1 = min(n_b, b_i + 3)
            xl_free[b_i] = float(np.mean(xl_raw[i0:i1]))
            xr_free[b_i] = float(np.mean(xr_raw[i0:i1]))

        # 2. Sensor perception visibility horizon on open road (adapts to speed & real radar reach)
        ego_spd = math.hypot(ego.vx_right_mps, ego.vy_fwd_mps)
        speed_horizon = float(np.clip(22.0 + 2.6 * ego_spd, 22.0, max_horizon_m))
        vis_reach = 22.0
        if yr.size > 0:
            in_fwd = (yr >= 2.0) & (yr <= max_horizon_m) & (np.abs(xr) <= 12.0)
            if np.any(in_fwd):
                vis_reach = max(vis_reach, float(np.percentile(yr[in_fwd], 92)) + 4.0)
        for b_i in range(n_b - 1, 1, -1):
            if math.isfinite(float(corridor.x_left_wall_m[b_i])) or math.isfinite(float(corridor.x_right_wall_m[b_i])):
                vis_reach = max(vis_reach, float(corridor.y_bins_m[b_i]) + 3.0)
                break
        open_horizon_m = float(np.clip(min(max(speed_horizon, vis_reach), max_horizon_m), 18.0, max_horizon_m))

        y_stop = open_horizon_m
        blocked_by = "OPEN"

        # 3. Direct Occupancy-Grid Close Side-Wall Narrowing + Frontal Blocker Scan
        # First narrow xl_free / xr_free down to +-0.85 m for close parallel side walls before ever truncating y_stop.
        # Excludes CLUTTER_OVERHEAD_SIGN & CLUTTER_FOLIAGE so bridges/trees never truncate the road.
        solid_occ = (
            (log_odds >= 2.6)
            & (hits >= 2.5)
            & ((cell_class == CLUTTER_OBJECT) | (cell_class == CLUTTER_GUARDRAIL) | (cell_class == CLUTTER_BUILDING))
        )
        side_wall_occ = (
            (log_odds >= 2.6)
            & (hits >= 2.5)
            & ((cell_class == CLUTTER_GUARDRAIL) | (cell_class == CLUTTER_BUILDING))
        )
        for b_i in range(1, min(n_b, int(math.ceil(y_stop)))):
            y_m = float(corridor.y_bins_m[b_i])
            if y_m >= y_stop:
                break
            xc = float(corridor.x_center_m[b_i])
            iy0 = max(0, int((y_m - 0.5 - self.Y_MIN) / self.CELL_SIZE))
            iy1 = min(self.NY, iy0 + 2)
            if iy0 >= iy1:
                continue

            # 3A. Narrow-first: pull left/right free edge inward for close side walls in [0.85..2.2 m]
            ix_l0 = max(0, int(math.floor((xc - 2.2 - self.X_MIN) / self.CELL_SIZE)))
            ix_l1 = min(self.NX, int(math.ceil((xc - ego_half_w - self.X_MIN) / self.CELL_SIZE)))
            if ix_l0 < ix_l1 and np.any(side_wall_occ[iy0:iy1, ix_l0:ix_l1]):
                cols_l = np.flatnonzero(np.any(side_wall_occ[iy0:iy1, ix_l0:ix_l1], axis=0))
                x_inner_l = self.X_MIN + (ix_l0 + int(cols_l[-1]) + 0.5) * self.CELL_SIZE + 0.25
                xl_free[b_i] = max(xl_free[b_i], min(xc - ego_half_w, x_inner_l))

            ix_r0 = max(0, int(math.floor((xc + ego_half_w - self.X_MIN) / self.CELL_SIZE)))
            ix_r1 = min(self.NX, int(math.ceil((xc + 2.2 - self.X_MIN) / self.CELL_SIZE)))
            if ix_r0 < ix_r1 and np.any(side_wall_occ[iy0:iy1, ix_r0:ix_r1]):
                cols_r = np.flatnonzero(np.any(side_wall_occ[iy0:iy1, ix_r0:ix_r1], axis=0))
                x_inner_r = self.X_MIN + (ix_r0 + int(cols_r[0]) + 0.5) * self.CELL_SIZE - 0.25
                xr_free[b_i] = min(xr_free[b_i], max(xc + ego_half_w, x_inner_r))

            # 3B. Frontal blocker scan strictly inside the +-0.85 m center-path tube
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
        for t in tracks:
            if not t.is_confirmed_or_coasted:
                continue
            if t.y < 1.5 or t.y > max_horizon_m:
                continue
            # Project track oriented footprint onto longitudinal (Y) and lateral (X) extents
            hdg = math.radians(t.orientation_deg)
            ch = abs(math.cos(hdg))
            sh = abs(math.sin(hdg))
            half_len_y = 0.5 * (t.major_size * ch + t.minor_size * sh)
            half_wid_x = 0.5 * (t.major_size * sh + t.minor_size * ch)

            y_near = max(2.0, t.y - half_len_y - 0.7)
            y_far = min(float(n_b), t.y + half_len_y + 0.5)
            obs_x_l = t.x - half_wid_x - 0.35
            obs_x_r = t.x + half_wid_x + 0.35

            b_ref = int(np.clip(round(t.y) - 1, 0, n_b - 1))
            xc_t = float(corridor.x_center_m[b_ref])

            # Does the obstacle overlap the ego driving tube [xc - ego_half_w, xc + ego_half_w]?
            in_ego_tube = (obs_x_l <= xc_t + ego_half_w) and (obs_x_r >= xc_t - ego_half_w)
            if in_ego_tube:
                if y_near < y_stop:
                    y_stop = y_near
                    blocked_by = "DYNAMIC" if not t.is_stationary else "STATIC"
            else:
                # Shoulder / adjacent-lane obstacle: smoothly carve that side of the corridor!
                b0 = max(0, int(math.floor(y_near - 2.0)) - 1)
                b1 = min(n_b, int(math.ceil(y_far + 1.5)))
                for b_i in range(b0, b1):
                    yb = float(corridor.y_bins_m[b_i])
                    # Smooth 2 m ramp-in / 1.5 m ramp-out taper
                    if yb < y_near:
                        w_tap = max(0.0, 1.0 - (y_near - yb) / 2.0)
                    elif yb > y_far:
                        w_tap = max(0.0, 1.0 - (yb - y_far) / 1.5)
                    else:
                        w_tap = 1.0
                    if w_tap <= 0.0:
                        continue
                    if obs_x_r < xc_t:
                        # Left-side obstacle pulls left corridor edge rightward
                        target_l = max(xl_free[b_i], obs_x_r)
                        xl_free[b_i] = xl_free[b_i] + w_tap * (target_l - xl_free[b_i])
                    elif obs_x_l > xc_t:
                        # Right-side obstacle pulls right corridor edge leftward
                        target_r = min(xr_free[b_i], obs_x_l)
                        xr_free[b_i] = xr_free[b_i] + w_tap * (target_r - xr_free[b_i])

        # 5. Pinch-Point / Squeeze Check (two shoulder obstacles narrowing passable gap < 2.3 m)
        for b_i in range(1, min(n_b, int(math.ceil(y_stop)))):
            y_m = float(corridor.y_bins_m[b_i])
            if y_m >= y_stop:
                break
            if (xr_free[b_i] - xl_free[b_i]) < min_pass_w:
                y_cand = max(2.0, y_m - 0.8)
                if y_cand < y_stop:
                    y_stop = y_cand
                    blocked_by = "SQUEEZE"
                break

        # 6. Asymmetric Temporal Smoothing (fast shrink on obstacles, smooth expand when path opens)
        target_len = float(np.clip(y_stop, 2.0, max_horizon_m))
        alpha_len = 0.65 if target_len < self._drivable_len_smooth else 0.18
        self._drivable_len_smooth = alpha_len * target_len + (1.0 - alpha_len) * self._drivable_len_smooth

        corridor.x_left_free_m = xl_free.astype(np.float32)
        corridor.x_right_free_m = xr_free.astype(np.float32)
        corridor.drivable_length_m = float(self._drivable_len_smooth)
        corridor.blocked_by = blocked_by
