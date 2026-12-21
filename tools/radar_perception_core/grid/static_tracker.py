"""
========================================================================================
Stage 2A-B: Static Obstacle CCL & World-Anchored S* Tracker (`grid/static_tracker.py`)
========================================================================================

WHAT THIS FILE DOES:
  Extracts discrete static obstacles from the DOGMa grid, maintains persistent
  world-anchored Static Track IDs (`S10001+`), and detects perpendicular zero-Doppler
  crossing VRUs (pedestrians/cyclists) for promotion into the dynamic tracker.

HOW IT WORKS:
  1. `_extract_components`: Runs anisotropic gap-bridging CCL (`+-2` cells Y = +-1.0 m,
     `+-1` cell X = +-0.5 m) so a multi-meter parked car merges into ONE clean box.
  2. `_filter_detections`: Separates elongated residual guardrails, enforces the Two-Tier
     Safety Gate (Hard Inner Gate <= 2.2 m always kept; outer clusters vetoed if behind
     walls or weak boundary specks).
  3. `update`: Associates detections to persistent `_StaticTrackSlot`s, coasts through
     momentary occlusions (up to 4 emitted / 8 retained frames), and triggers Cross-Cell
     Motion Promotion when a compact (< 3.0 m) road-corridor S* track crawls laterally
     at slow ego speed (<= 3.5 m/s) with near-zero radial Doppler (`vr ~ 0`).

HOW THIS DIFFERS FROM / EXCELS OVER THE OLD ONBOARD TI TLV3 TRACKER:
  - Old tracker: blind to perpendicular zero-Doppler crossing pedestrians/cyclists when
    `vr ~ 0` (falling below the Doppler noise floor) and shattered parked cars into
    multiple short-lived IDs.
  - Custom tracker: merges parked cars into single stable `S10001+` boxes AND catches
    zero-Doppler crossing VRUs via cross-cell lateral displacement promotion (`S* -> D*`).

C++ MIRROR: Planned Phase 2 split `src/grid/static_tracker.cpp`
TUNING:     `tuning.py -> OccupancyGridTuning`
========================================================================================
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np

from ..data_models import (
    CLUTTER_BUILDING,
    CLUTTER_FOLIAGE,
    CLUTTER_GUARDRAIL,
    CLUTTER_NOISE,
    CLUTTER_OBJECT,
    CLUTTER_OVERHEAD_SIGN,
    STATIC_TID_START,
    TRACK_STATE_CONFIRMED,
    ZONE_BEYOND_STRUCTURE,
    ZONE_DRIVABLE_ROAD,
    ZONE_ROAD_BOUNDARY,
    EgoState,
    PointAnnotations,
    RoadCorridorState,
    TrackOutput,
)
from ..profile import SceneStructureProfile
from ..tuning import DEFAULT_TUNING, OccupancyGridTuning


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


class StaticObjectTracker:
    """World-anchored static obstacle CCL extractor and persistent S10001+ ID tracker."""

    def __init__(self, tuning: Optional[OccupancyGridTuning] = None) -> None:
        self.tuning = tuning or DEFAULT_TUNING.grid
        self._slots: List[_StaticTrackSlot] = []
        self._next_static_tid: int = STATIC_TID_START

    def reset(self) -> None:
        self._slots.clear()
        self._next_static_tid = STATIC_TID_START

    @staticmethod
    def _warp_xy(x: float, y: float, dx: float, dy: float, dyaw: float) -> Tuple[float, float]:
        c = math.cos(dyaw)
        s = math.sin(dyaw)
        rx = x - dx
        ry = y - dy
        return rx * c + ry * s, -rx * s + ry * c

    def warp_ego(self, ego: EgoState) -> None:
        """Warps existing static track centroids & promotion anchors into the new sensor frame."""
        if ego.is_standstill:
            return
        for st in self._slots:
            st.x, st.y = self._warp_xy(st.x, st.y, ego.delta_x_m, ego.delta_y_m, ego.delta_yaw_rad)
            st.init_x_warped, st.init_y_warped = self._warp_xy(
                st.init_x_warped, st.init_y_warped, ego.delta_x_m, ego.delta_y_m, ego.delta_yaw_rad
            )

    def _extract_components(self, obstacle_cand_mask: np.ndarray) -> List[List[Tuple[int, int]]]:
        t = self.tuning
        ny_max, nx_max = obstacle_cand_mask.shape
        cand_coords = np.argwhere(obstacle_cand_mask)
        visited = np.zeros((ny_max, nx_max), dtype=bool)
        components: List[List[Tuple[int, int]]] = []
        dy_range = range(-t.static_ccl_dy_rad, t.static_ccl_dy_rad + 1)
        dx_range = range(-t.static_ccl_dx_rad, t.static_ccl_dx_rad + 1)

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
                for dy_n in dy_range:
                    ny = cy + dy_n
                    if ny < 0 or ny >= ny_max:
                        continue
                    for dx_n in dx_range:
                        nx = cx + dx_n
                        if nx < 0 or nx >= nx_max:
                            continue
                        if not visited[ny, nx] and obstacle_cand_mask[ny, nx]:
                            visited[ny, nx] = True
                            q.append((ny, nx))
            components.append(comp)
        return components

    def _filter_detections(
        self,
        components: List[List[Tuple[int, int]]],
        log_odds: np.ndarray,
        hits: np.ndarray,
        snr_mean: np.ndarray,
        cell_class: np.ndarray,
        road_corridor: RoadCorridorState,
        hard_inner_gate_m: float,
        scene_profile: SceneStructureProfile,
        pt_cell_map: Dict[Tuple[int, int], List[int]],
        left_walls: List[float],
        right_walls: List[float],
    ) -> List[Dict[str, object]]:
        t = self.tuning
        obs_dets: List[Dict[str, object]] = []
        for comp in components:
            ys_c = np.array([t.y_min_m + (cy + 0.5) * t.cell_size_m for cy, _ in comp], dtype=np.float64)
            xs_c = np.array([t.x_min_m + (cx + 0.5) * t.cell_size_m for _, cx in comp], dtype=np.float64)
            ws_c = np.array([max(0.1, float(log_odds[cy, cx])) for cy, cx in comp], dtype=np.float64)
            snrs_c = np.array([float(snr_mean[cy, cx]) for cy, cx in comp], dtype=np.float64)

            cx_m = float(np.sum(xs_c * ws_c) / np.sum(ws_c))
            cy_m = float(np.sum(ys_c * ws_c) / np.sum(ws_c))
            span_x = float(np.max(xs_c) - np.min(xs_c)) + t.cell_size_m
            span_y = float(np.max(ys_c) - np.min(ys_c)) + t.cell_size_m
            mean_ex_snr = float(np.mean(snrs_c))

            # Residual guardrail / roadside facade heuristic
            if (
                span_y >= t.guardrail_min_span_y_m
                and span_x <= t.guardrail_max_span_x_m
                and t.guardrail_min_abs_x_m <= abs(cx_m) <= t.guardrail_max_abs_x_m
            ):
                for cy_i, cx_i in comp:
                    cell_class[cy_i, cx_i] = CLUTTER_GUARDRAIL
                if cx_m < 0.0:
                    left_walls.append(cx_m)
                else:
                    right_walls.append(cx_m)
                continue

            # Two-Tier Safety Gate
            b_idx = int(np.clip(round(cy_m) - 1, 0, len(road_corridor.x_center_m) - 1))
            xc_here = float(road_corridor.x_center_m[b_idx])
            min_d_c = float(np.min(np.abs(xs_c - xc_here)))
            in_path = min_d_c <= hard_inner_gate_m
            max_lo = float(np.max(ws_c))
            if max_lo < (t.two_tier_lo_inpath if in_path else t.two_tier_lo_outer):
                continue
            if not in_path:
                c_iy = int(np.clip(math.floor((cy_m - t.y_min_m) / t.cell_size_m), 0, t.ny - 1))
                c_ix = int(np.clip(math.floor((cx_m - t.x_min_m) / t.cell_size_m), 0, t.nx - 1))
                zone_here = int(road_corridor.zone_grid[c_iy, c_ix])
                if zone_here == ZONE_BEYOND_STRUCTURE or abs(cx_m - xc_here) > t.open_road_max_dx_m:
                    continue
                if scene_profile.suppress_weak_boundary_specks and zone_here == ZONE_ROAD_BOUNDARY:
                    mean_hits = float(np.mean([hits[cy_i, cx_i] for cy_i, cx_i in comp]))
                    if (
                        len(comp) <= scene_profile.weak_boundary_max_cells
                        and mean_hits <= scene_profile.weak_boundary_max_hits
                        and mean_ex_snr < scene_profile.pole_near_snr_min_db
                    ):
                        continue

            if (not in_path) and len(comp) == 1 and mean_ex_snr < t.single_cell_min_snr_db:
                cy_i, cx_i = comp[0]
                cell_class[cy_i, cx_i] = CLUTTER_NOISE
                continue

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
        return obs_dets

    def update(
        self,
        obstacle_cand_mask: np.ndarray,
        log_odds: np.ndarray,
        hits: np.ndarray,
        snr_mean: np.ndarray,
        cell_class: np.ndarray,
        road_corridor: RoadCorridorState,
        hard_inner_gate_m: float,
        scene_profile: SceneStructureProfile,
        pt_cell_map: Dict[Tuple[int, int], List[int]],
        annotations: PointAnnotations,
        ego: EgoState,
        dt_s: float,
        left_walls: List[float],
        right_walls: List[float],
    ) -> Tuple[List[TrackOutput], List[Tuple[float, float, float, float]]]:
        """Extracts static obstacles, updates persistent S* tracks, and returns promotion candidates."""
        t = self.tuning
        components = self._extract_components(obstacle_cand_mask)
        obs_dets = self._filter_detections(
            components, log_odds, hits, snr_mean, cell_class, road_corridor,
            hard_inner_gate_m, scene_profile, pt_cell_map, left_walls, right_walls,
        )

        matched_det = [False] * len(obs_dets)
        promotions: List[Tuple[float, float, float, float]] = []
        active_outputs: List[TrackOutput] = []
        surviving: List[_StaticTrackSlot] = []

        for st in self._slots:
            best_j = -1
            best_d = t.assoc_max_dist_m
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
                pa = t.pos_ema_alpha
                sa = t.size_ema_alpha
                na = t.snr_ema_alpha
                st.x = pa * float(det["x"]) + (1.0 - pa) * st.x
                st.y = pa * float(det["y"]) + (1.0 - pa) * st.y
                st.major_size = sa * float(det["major"]) + (1.0 - sa) * st.major_size
                st.minor_size = sa * float(det["minor"]) + (1.0 - sa) * st.minor_size
                st.orientation_deg = float(det["ori"])
                st.excess_snr_mean = na * float(det["snr"]) + (1.0 - na) * st.excess_snr_mean
                st.age += 1
                st.hits += 1
                st.misses = 0

                # Cross-cell motion promotion for perpendicular zero-Doppler crossing targets
                if (
                    not st.promoted
                    and st.age >= t.promo_min_age
                    and st.hits >= t.promo_min_hits
                    and st.major_size < t.promo_max_major_m
                    and float(det["major"]) < t.promo_max_major_m
                    and best_d <= t.promo_max_match_dist_m
                ):
                    ego_spd_here = math.hypot(ego.vx_right_mps, ego.vy_fwd_mps)
                    if ego_spd_here <= t.promo_max_ego_spd_mps and t.promo_min_y_m <= st.y <= t.promo_max_y_m:
                        b_idx_p = int(np.clip(round(st.y) - 1, 0, len(road_corridor.x_center_m) - 1))
                        xc_p = float(road_corridor.x_center_m[b_idx_p])
                        g_ix_p = int(math.floor((st.x - t.x_min_m) / t.cell_size_m))
                        g_iy_p = int(math.floor((st.y - t.y_min_m) / t.cell_size_m))
                        in_road_zone = (
                            0 <= g_ix_p < t.nx
                            and 0 <= g_iy_p < t.ny
                            and int(road_corridor.zone_grid[g_iy_p, g_ix_p]) == ZONE_DRIVABLE_ROAD
                            and int(cell_class[g_iy_p, g_ix_p]) == CLUTTER_OBJECT
                        )
                        if in_road_zone and abs(st.x - xc_p) <= t.promo_max_d_center_m:
                            disp_x = st.x - st.init_x_warped
                            disp_y = st.y - st.init_y_warped
                            disp_total = math.hypot(disp_x, disp_y)
                            elapsed = max(st.age * dt_s, 0.25)
                            vx_est = disp_x / elapsed
                            vy_est = disp_y / elapsed
                            spd_est = disp_total / elapsed
                            if (
                                abs(disp_x) >= t.promo_min_disp_x_m
                                and abs(vx_est) >= t.promo_min_vx_mps
                                and abs(disp_x) >= t.promo_lat_dom_ratio * abs(disp_y)
                                and t.promo_min_spd_mps <= spd_est <= t.promo_max_spd_mps
                            ):
                                promotions.append((st.x, st.y, vx_est, vy_est))
                                st.promoted = True
                                for cy_i, cx_i in det["cells"]:  # type: ignore[union-attr]
                                    log_odds[cy_i, cx_i] = 0.0
                                    hits[cy_i, cx_i] = 0.0
                                continue

                pts_list = det["pts"]  # type: ignore[assignment]
                for p_i in pts_list:
                    annotations.assigned_track_id[p_i] = st.tid
                    annotations.clutter_hint[p_i] = CLUTTER_OBJECT

                surviving.append(st)
                if st.hits >= t.confirm_hits:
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
                g_ix = int(math.floor((st.x - t.x_min_m) / t.cell_size_m))
                g_iy = int(math.floor((st.y - t.y_min_m) / t.cell_size_m))
                in_b = (0 <= g_ix < t.nx) and (0 <= g_iy < t.ny)
                reclassified_clutter = in_b and (
                    int(cell_class[g_iy, g_ix])
                    in (CLUTTER_FOLIAGE, CLUTTER_OVERHEAD_SIGN, CLUTTER_GUARDRAIL, CLUTTER_BUILDING)
                    or int(road_corridor.zone_grid[g_iy, g_ix]) == ZONE_BEYOND_STRUCTURE
                )
                max_miss = t.max_miss_confirmed if st.hits >= t.confirm_hits else t.max_miss_tentative
                if (
                    (not reclassified_clutter)
                    and st.misses <= max_miss
                    and (abs(st.x) <= t.survive_max_abs_x_m)
                    and (t.survive_min_y_m <= st.y <= t.y_max_m)
                ):
                    surviving.append(st)
                    if st.hits >= t.confirm_hits and st.misses <= t.max_miss_coast_emit:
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
            if matched_det[j] or len(surviving) >= t.max_static_tracks:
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

        self._slots = surviving
        return active_outputs, promotions
