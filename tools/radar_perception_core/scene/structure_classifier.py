"""
========================================================================================
Stage 2A-2: 5-Class DOGMa Structural Scene Classifier (`scene/structure_classifier.py`)
========================================================================================

WHAT THIS FILE DOES:
  Segments static DOGMa occupancy cells into 5 strictly disjoint semantic structure
  classes with persistent Foxglove IDs (`W1..`, `B1..`, `F1..`):
    1. `BUILDING`     : Large/deep solid structures & shadowed corners.
    2. `WALL`         : Elongated roadside walls / guardrails (incl. column-band ridges).
    3. `FOLIAGE_CURB` : Low-SNR / speckled / micro-Doppler roadside trees & bushes.
    4. `POLE_EXEMPT`  : Compact high-SNR, low-variance metallic poles (rescued from walls).
    5. `HARD_GUARD` / `ROAD_OBJECT` : Remaining in-road / shoulder obstacle footprints.

HOW IT WORKS:
  Runs a strict mask-first pipeline (single-owner cells -> zero overlaps):
    - Step 2A: Isotropic CCL + 2x2 PCA + crossing-pedestrian wake guard.
    - Step 2B: Column-band longitudinal wall scan + building corner shadow absorption.
    - Step 2C: Range-adaptive deterministic `POLE_EXEMPT` rescue (with wide-body & wall
      contrast checks so bright parked cars or uniformly bright walls never fragment).
    - Step 2C-2: Dedicated `FOLIAGE_CURB` pass (`hits <= 3.1` safety cap prevents real
      masonry walls from ever being mislabeled as foliage).
    - Step 2D: Parallel-wall NMS, persistent `W*/B*/F*` ID association, and OBB overlap
      priority deduplication (`HARD_GUARD > BUILDING > WALL > ROAD_OBJECT > FOLIAGE_CURB`).

HOW THIS DIFFERS FROM / EXCELS OVER THE OLD ONBOARD TI TLV3 TRACKER:
  - Old tracker: had zero understanding of walls, buildings, poles, or foliage — every
    wall corner or roadside tree spawned jittery dynamic/static boxes or bled into lanes.
  - Custom tracker: cleanly separates architecture from road obstacles, rescues bright
    metallic poles at 12-50 m, and prevents behind-wall mirror ghosts.

C++ MIRROR: `app/src/main/cpp/radar_perception_core/src/scene/structure_classifier.cpp`
TUNING:     `tuning.py -> SceneAnalyzerTuning` & `profile.py -> SceneStructureProfile`
========================================================================================
"""

from __future__ import annotations

import math
from typing import Callable, List, Optional, Tuple

import numpy as np

from ..data_models import EgoState, SceneStructureDetection
from ..profile import SceneStructureProfile
from ..tuning import DEFAULT_TUNING, SceneAnalyzerTuning
from .connected_components import (
    compute_behind_free_frac,
    compute_component_pca,
    extract_ccl,
    point_in_obb,
)

_STRUCT_PRIORITY = {
    "HARD_GUARD": 5,
    "BUILDING": 4,
    "WALL": 3,
    "ROAD_OBJECT": 2,
    "FOLIAGE_CURB": 1,
}


class StructureClassifier:
    """Mask-first 5-class BEV structural classifier with persistent ID tracking."""

    def __init__(
        self,
        x_min: float,
        y_min: float,
        cell_size: float,
        nx: int,
        ny: int,
        scene_profile: SceneStructureProfile,
        tuning: Optional[SceneAnalyzerTuning] = None,
    ) -> None:
        self.X_MIN = float(x_min)
        self.Y_MIN = float(y_min)
        self.CELL_SIZE = float(cell_size)
        self.NX = int(nx)
        self.NY = int(ny)
        self.scene_profile = scene_profile
        self.tuning = tuning or DEFAULT_TUNING.scene
        self._prev_structs: List[Tuple[str, str, float, float]] = []
        self._next_wall_id: int = 1
        self._next_bldg_id: int = 1
        self._next_foliage_id: int = 1

    def reset(self) -> None:
        self._prev_structs.clear()
        self._next_wall_id = 1
        self._next_bldg_id = 1
        self._next_foliage_id = 1

    def classify(
        self,
        obstacle_cand_mask: np.ndarray,
        log_odds: np.ndarray,
        hits: np.ndarray,
        snr_mean: np.ndarray,
        ego: EgoState,
        kappa_ema: float,
        hard_inner_gate_m: float,
        center_at_y: Callable[[float], float],
        center_at_y_arr: Callable[[np.ndarray], np.ndarray],
        snr_var: Optional[np.ndarray] = None,
        foliage_mask: Optional[np.ndarray] = None,
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, List[SceneStructureDetection], List[float], List[float]]:
        """
        Runs Steps 2A -> 2B -> 2B-2 -> 2C -> 2C-2 -> 2D and returns:
          `(wall_mask, bldg_mask, foliage_curb_mask, bright_pole_exempt, detected_structures, left_walls, right_walls)`
        """
        t = self.tuning
        prof = self.scene_profile

        def _pca(comp: List[Tuple[int, int]]):
            return compute_component_pca(comp, self.X_MIN, self.Y_MIN, self.CELL_SIZE, center_at_y_arr)

        wall_mask = np.zeros((self.NY, self.NX), dtype=bool)
        bldg_mask = np.zeros((self.NY, self.NX), dtype=bool)
        foliage_curb_mask = np.zeros((self.NY, self.NX), dtype=bool)
        detected_structures: List[SceneStructureDetection] = []
        left_walls: List[float] = []
        right_walls: List[float] = []

        # Step 2A: Classify isotropic CCL components into disjoint bldg_mask / wall_mask
        for comp in extract_ccl(obstacle_cand_mask, dy_rad=t.step2a_ccl_dy_rad, dx_rad=t.step2a_ccl_dx_rad):
            if len(comp) < t.step2a_min_cells:
                continue
            _, _, _, min_d_center, cx_m, cy_m, l_maj, l_min, ang, area_m2, eig_ratio = _pca(comp)
            if min_d_center <= hard_inner_gate_m:
                continue
            road_ang = math.atan2(1.0, -kappa_ema * cy_m)
            raw_d_ang = abs(math.degrees(ang - road_ang)) % 180.0
            delta_road_ang_deg = min(raw_d_ang, 180.0 - raw_d_ang)
            comp_hits = float(np.mean([hits[cy_i, cx_i] for cy_i, cx_i in comp]))

            # Crossing-pedestrian wake guard: block transverse decaying wakes near road center
            is_crossing_wake = (
                abs(cx_m) <= prof.wake_guard_max_abs_x_m
                and delta_road_ang_deg >= prof.wake_guard_min_angle_to_road_deg
                and comp_hits < t.wake_guard_max_hits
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

        # Step 2B: Longitudinal column-band wall mask
        non_bldg_cand = obstacle_cand_mask & (~bldg_mask)
        col_counts = np.sum(non_bldg_cand, axis=0)
        for ix in range(1, self.NX - 1):
            cx_band = self.X_MIN + (ix + 0.5) * self.CELL_SIZE
            if abs(cx_band) < hard_inner_gate_m or abs(cx_band) > t.col_band_max_abs_x_m:
                continue
            if int(col_counts[ix - 1] + col_counts[ix] + col_counts[ix + 1]) < t.col_band_min_hits:
                continue
            ys_hit = np.flatnonzero(np.any(non_bldg_cand[:, ix - 1 : ix + 2], axis=1))
            if ys_hit.size >= t.col_band_min_hits:
                span_y_band = float(ys_hit[-1] - ys_hit[0]) * self.CELL_SIZE
                if span_y_band >= prof.wall_band_min_span_y_m:
                    for iy_h in ys_hit:
                        y_m = self.Y_MIN + (iy_h + 0.5) * self.CELL_SIZE
                        xc_y = center_at_y(y_m)
                        for dx_col in (-1, 0, 1):
                            c_ix = ix + dx_col
                            if non_bldg_cand[iy_h, c_ix]:
                                x_m = self.X_MIN + (c_ix + 0.5) * self.CELL_SIZE
                                if abs(x_m - xc_y) > hard_inner_gate_m:
                                    wall_mask[iy_h, c_ix] = True

        # Step 2B-2: Building corner absorption
        if np.any(wall_mask) or np.any(bldg_mask):
            solid_wb = wall_mask | bldg_mask
            r_cells = max(1, int(round(prof.corner_neighbor_radius_m / self.CELL_SIZE)))
            rem_outer = obstacle_cand_mask & (~solid_wb)
            for comp in extract_ccl(rem_outer, dy_rad=t.step2a_ccl_dy_rad, dx_rad=t.step2a_ccl_dx_rad):
                if len(comp) < t.corner_min_cells:
                    continue
                _, _, _, min_d_center, cx_m, cy_m, _, _, _, _, _ = _pca(comp)
                if min_d_center < prof.corner_min_d_center_m:
                    continue
                comp_hits = float(np.mean([hits[cy_i, cx_i] for cy_i, cx_i in comp]))
                if comp_hits < prof.corner_min_hits:
                    continue
                c_iy = int(np.clip(math.floor((cy_m - self.Y_MIN) / self.CELL_SIZE), 0, self.NY - 1))
                c_ix = int(np.clip(math.floor((cx_m - self.X_MIN) / self.CELL_SIZE), 0, self.NX - 1))
                y0_c = max(0, c_iy - r_cells)
                y1_c = min(self.NY, c_iy + r_cells + 1)
                x0_c = max(0, c_ix - r_cells)
                x1_c = min(self.NX, c_ix + r_cells + 1)
                behind_free = compute_behind_free_frac(
                    cx_m, cy_m, log_odds, self.X_MIN, self.Y_MIN, self.CELL_SIZE,
                    self.NX, self.NY, t.behind_free_radii_m, t.behind_free_lo_thresh,
                )
                if np.any(solid_wb[y0_c:y1_c, x0_c:x1_c]) and behind_free <= prof.corner_max_behind_free_frac:
                    for cy_i, cx_i in comp:
                        bldg_mask[cy_i, cx_i] = True

        # Step 2C: Range-adaptive deterministic POLE_EXEMPT rescue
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
            y_cnt = base_pole_cand.astype(np.int32).copy()
            for shift in range(1, t.pole_compact_y_rad + 1):
                y_cnt[shift:, :] += base_pole_cand[:-shift, :]
                y_cnt[:-shift, :] += base_pole_cand[shift:, :]
            x_cnt = base_pole_cand.astype(np.int32).copy()
            for shift in range(1, t.pole_compact_x_rad + 1):
                x_cnt[:, shift:] += base_pole_cand[:, :-shift]
                x_cnt[:, :-shift] += base_pole_cand[:, shift:]
            compact_pole = base_pole_cand & (y_cnt <= t.pole_compact_max_cnt) & (x_cnt <= t.pole_compact_max_cnt)

            non_wall_cand = obstacle_cand_mask & (~wall_mask) & (~bldg_mask)
            bright_pole_exempt = np.zeros_like(base_pole_cand)
            if np.any(compact_pole):
                for p_iy, p_ix in np.argwhere(compact_pole).tolist():
                    y0_w = max(0, p_iy - t.pole_wall_nbr_y_rad)
                    y1_w = min(self.NY, p_iy + t.pole_wall_nbr_y_rad + 1)
                    x0_w = max(0, p_ix - t.pole_wall_nbr_x_rad)
                    x1_w = min(self.NX, p_ix + t.pole_wall_nbr_x_rad + 1)
                    y0_b = max(0, p_iy - t.pole_body_y_rad)
                    y1_b = min(self.NY, p_iy + t.pole_body_y_rad + 1)
                    if int(np.sum(non_wall_cand[y0_b:y1_b, x0_w:x1_w])) >= t.pole_wide_body_min_cells:
                        continue
                    nbr_wall = wall_mask[y0_w:y1_w, x0_w:x1_w] & (~base_pole_cand[y0_w:y1_w, x0_w:x1_w])
                    if np.any(nbr_wall):
                        nbr_snr = float(np.mean(snr_mean[y0_w:y1_w, x0_w:x1_w][nbr_wall]))
                        if float(snr_mean[p_iy, p_ix]) - nbr_snr < prof.pole_local_contrast_min_db:
                            continue
                    elif bool(wall_mask[p_iy, p_ix]) or not bool(is_mid_range[p_iy, 0]):
                        continue
                    bright_pole_exempt[p_iy, p_ix] = True
        else:
            bright_pole_exempt = base_pole_cand

        wall_mask = wall_mask & (~bldg_mask) & (~bright_pole_exempt)

        # Step 2C-2: Dedicated FOLIAGE_CURB pass
        xs_grid = (self.X_MIN + (np.arange(self.NX, dtype=np.float32) + 0.5) * self.CELL_SIZE)[None, :]
        xc_grid = center_at_y_arr(ys_grid)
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
            for comp in extract_ccl(foliage_cand, dy_rad=prof.foliage_ccl_dy_rad, dx_rad=prof.foliage_ccl_dx_rad):
                if len(comp) < prof.foliage_min_cells:
                    continue
                ys_c = [self.Y_MIN + (cy + 0.5) * self.CELL_SIZE for cy, _ in comp]
                span_y = max(ys_c) - min(ys_c) + self.CELL_SIZE
                if span_y >= prof.foliage_min_span_y_m or len(comp) >= t.foliage_fallback_min_cells:
                    foliage_comps.append(comp)
                    for cy_i, cx_i in comp:
                        foliage_curb_mask[cy_i, cx_i] = True

        road_obj_mask = obstacle_cand_mask & (~bldg_mask) & (~wall_mask) & (~bright_pole_exempt) & (~foliage_curb_mask)

        # Step 2D: Extract non-overlapping detections with persistent W*/B*/F* IDs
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
            best_d = t.sid_assoc_max_dist_m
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

        # 1) Buildings
        for comp in extract_ccl(bldg_mask, dy_rad=t.step2a_ccl_dy_rad, dx_rad=t.step2a_ccl_dx_rad):
            if len(comp) < t.bldg_emit_min_cells:
                continue
            _, _, d_lat_signed, min_d_center, cx_m, cy_m, l_maj, l_min, ang, area_m2, eig_ratio = _pca(comp)
            sid = _assign_sid("BUILDING", cx_m, cy_m)
            detected_structures.append(
                SceneStructureDetection(
                    label="BUILDING", cx_m=cx_m, cy_m=cy_m, l_maj_m=l_maj, l_min_m=l_min,
                    angle_rad=ang, area_m2=area_m2, eig_ratio=eig_ratio,
                    min_d_center_m=min_d_center, sid=sid,
                )
            )
            if float(np.mean(d_lat_signed)) < 0.0:
                left_walls.append(cx_m)
            else:
                right_walls.append(cx_m)

        # 2) Walls with parallel-wall NMS / merge
        wall_comps = extract_ccl(wall_mask, dy_rad=t.wall_ccl_dy_rad, dx_rad=t.wall_ccl_dx_rad)
        merged_wall_comps: List[List[Tuple[int, int]]] = []
        for comp in wall_comps:
            if len(comp) < t.wall_emit_min_cells:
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
                if abs(xm_c - mxm) <= t.wall_nms_max_dx_cells and (
                    y0_c <= my1 + t.wall_nms_dy_pad_cells and y1_c >= my0 - t.wall_nms_dy_pad_cells
                ):
                    m_comp.extend(comp)
                    merged_into = True
                    break
            if not merged_into:
                merged_wall_comps.append(list(comp))

        for comp in merged_wall_comps:
            _, _, d_lat_signed, min_d_center, cx_m, cy_m, l_maj, l_min, ang, area_m2, eig_ratio = _pca(comp)
            sid = _assign_sid("WALL", cx_m, cy_m)
            detected_structures.append(
                SceneStructureDetection(
                    label="WALL", cx_m=cx_m, cy_m=cy_m, l_maj_m=l_maj, l_min_m=l_min,
                    angle_rad=ang, area_m2=area_m2, eig_ratio=eig_ratio,
                    min_d_center_m=min_d_center, sid=sid,
                )
            )
            if float(np.mean(d_lat_signed)) < 0.0:
                left_walls.append(cx_m)
            else:
                right_walls.append(cx_m)

        # 2B) Foliage Curbs
        for comp in foliage_comps:
            _, _, _, min_d_center, cx_m, cy_m, l_maj, l_min, ang, area_m2, eig_ratio = _pca(comp)
            sid = _assign_sid("FOLIAGE_CURB", cx_m, cy_m)
            detected_structures.append(
                SceneStructureDetection(
                    label="FOLIAGE_CURB", cx_m=cx_m, cy_m=cy_m, l_maj_m=l_maj, l_min_m=l_min,
                    angle_rad=ang, area_m2=area_m2, eig_ratio=eig_ratio,
                    min_d_center_m=min_d_center, sid=sid,
                )
            )

        self._prev_structs = next_prev

        # 3) Isolated bright metallic poles
        for comp in extract_ccl(bright_pole_exempt, dy_rad=t.pole_ccl_rad, dx_rad=t.pole_ccl_rad):
            ys_c = [self.Y_MIN + (cy + 0.5) * self.CELL_SIZE for cy, _ in comp]
            xs_c = [self.X_MIN + (cx + 0.5) * self.CELL_SIZE for _, cx in comp]
            px_m = float(sum(xs_c) / len(xs_c))
            py_m = float(sum(ys_c) / len(ys_c))
            detected_structures.append(
                SceneStructureDetection(
                    label="POLE_EXEMPT", cx_m=px_m, cy_m=py_m, l_maj_m=0.8, l_min_m=0.8,
                    angle_rad=0.0, area_m2=len(comp) * (self.CELL_SIZE * self.CELL_SIZE),
                    eig_ratio=1.0, min_d_center_m=abs(px_m - center_at_y(py_m)),
                )
            )

        # 4) Disjoint road objects & hard-guarded shoulder vehicles
        for comp in extract_ccl(road_obj_mask, dy_rad=t.step2a_ccl_dy_rad, dx_rad=t.step2a_ccl_dx_rad):
            if len(comp) < t.road_obj_min_cells:
                continue
            _, _, _, min_d_center, cx_m, cy_m, l_maj, l_min, ang, area_m2, eig_ratio = _pca(comp)
            lbl = "HARD_GUARD" if min_d_center <= hard_inner_gate_m else "ROAD_OBJECT"
            detected_structures.append(
                SceneStructureDetection(
                    label=lbl, cx_m=cx_m, cy_m=cy_m, l_maj_m=l_maj, l_min_m=l_min,
                    angle_rad=ang, area_m2=area_m2, eig_ratio=eig_ratio,
                    min_d_center_m=min_d_center,
                )
            )

        # 4B) Oriented-Box overlap / containment priority deduplication
        def _boxes_overlap(a: SceneStructureDetection, b: SceneStructureDetection) -> bool:
            pad = t.obb_overlap_pad_m
            if (
                point_in_obb(b.cx_m, b.cy_m, a.cx_m, a.cy_m, a.l_maj_m, a.l_min_m, a.angle_rad, pad)
                or point_in_obb(a.cx_m, a.cy_m, b.cx_m, b.cy_m, b.l_maj_m, b.l_min_m, b.angle_rad, pad)
            ):
                return True
            ca, sa = math.cos(b.angle_rad), math.sin(b.angle_rad)
            hu = t.obb_major_probe_frac * b.l_maj_m
            return (
                point_in_obb(b.cx_m + hu * ca, b.cy_m + hu * sa, a.cx_m, a.cy_m, a.l_maj_m, a.l_min_m, a.angle_rad, 0.0)
                and point_in_obb(b.cx_m - hu * ca, b.cy_m - hu * sa, a.cx_m, a.cy_m, a.l_maj_m, a.l_min_m, a.angle_rad, 0.0)
            )

        poles_keep = [s for s in detected_structures if s.label == "POLE_EXEMPT"]
        non_poles = sorted(
            [s for s in detected_structures if s.label != "POLE_EXEMPT"],
            key=lambda s: (_STRUCT_PRIORITY.get(s.label, 0), s.area_m2),
            reverse=True,
        )
        kept_non_poles: List[SceneStructureDetection] = []
        for cand in non_poles:
            if any(_boxes_overlap(k, cand) for k in kept_non_poles):
                continue
            kept_non_poles.append(cand)
        detected_structures = kept_non_poles + poles_keep

        return wall_mask, bldg_mask, foliage_curb_mask, bright_pole_exempt, detected_structures, left_walls, right_walls
