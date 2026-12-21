"""
========================================================================================
Stage 2A-2: 2D Grid CCL, PCA & OBB Geometry Primitives (`scene/connected_components.py`)
========================================================================================

WHAT THIS FILE DOES:
  Provides fast, zero-SciPy 2D grid geometry primitives shared across `scene/` and
  `engine.py` so no connected-component or oriented-bounding-box math is duplicated:
    - `extract_ccl`: Rectangular-radius BFS connected components on boolean grid masks.
    - `compute_component_pca`: Closed-form 2x2 covariance eigendecomposition returning
      centroid, major/minor extents `(l_maj, l_min)`, orientation angle, area, and
      elongation ratio `l1 / l2`.
    - `compute_behind_free_frac`: Radial free-space shadow sampler (1.5..3.5 m behind
      an object) to distinguish solid building corners from isolated road obstacles.
    - `point_in_obb` & `obb_overlaps`: Exact oriented-bounding-box containment checks.

C++ MIRROR: `app/src/main/cpp/radar_perception_core/src/scene/connected_components.cpp`
========================================================================================
"""

from __future__ import annotations

import math
from collections import deque
from typing import Callable, List, Sequence, Tuple

import numpy as np


def extract_ccl(
    mask: np.ndarray,
    dy_rad: int,
    dx_rad: int,
) -> List[List[Tuple[int, int]]]:
    """Extracts 2D rectangular-radius connected components from a boolean grid mask."""
    ny, nx = mask.shape
    coords = np.argwhere(mask)
    if coords.shape[0] == 0:
        return []
    vis = np.zeros((ny, nx), dtype=bool)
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
            y1_n = min(ny, cy + dy_rad + 1)
            x0_n = max(0, cx - dx_rad)
            x1_n = min(nx, cx + dx_rad + 1)
            for ny_i in range(y0_n, y1_n):
                for nx_i in range(x0_n, x1_n):
                    if not vis[ny_i, nx_i] and mask[ny_i, nx_i]:
                        vis[ny_i, nx_i] = True
                        q.append((ny_i, nx_i))
        out_comps.append(comp)
    return out_comps


def compute_component_pca(
    comp: List[Tuple[int, int]],
    x_min: float,
    y_min: float,
    cell_size: float,
    center_at_y_arr: Callable[[np.ndarray], np.ndarray],
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, float, float, float, float, float, float, float, float]:
    """Closed-form 2x2 PCA shape descriptor for a connected grid component."""
    ys_c = np.array([y_min + (cy + 0.5) * cell_size for cy, _ in comp], dtype=np.float64)
    xs_c = np.array([x_min + (cx + 0.5) * cell_size for _, cx in comp], dtype=np.float64)
    xc_line = center_at_y_arr(ys_c)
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
    l_maj = float(np.max(u_proj) - np.min(u_proj)) + cell_size
    l_min = float(np.max(v_proj) - np.min(v_proj)) + cell_size
    area_m2 = len(comp) * (cell_size * cell_size)
    return xs_c, ys_c, d_lat_signed, min_d_center, cx_m, cy_m, l_maj, l_min, ang, area_m2, eig_ratio


def compute_behind_free_frac(
    cx_m: float,
    cy_m: float,
    log_odds: np.ndarray,
    x_min: float,
    y_min: float,
    cell_size: float,
    nx: int,
    ny: int,
    radii_m: Sequence[float] = (1.5, 2.0, 2.5, 3.0, 3.5),
    free_lo_thresh: float = -0.15,
) -> float:
    """Samples radial band behind `(cx_m, cy_m)` away from ego; low fraction indicates solid shadow."""
    r_c = math.hypot(cx_m, cy_m)
    if r_c < 1.0:
        return 1.0
    ux, uy = cx_m / r_c, cy_m / r_c
    free_cnt = 0
    tot_cnt = 0
    for dr in radii_m:
        bx = cx_m + ux * dr
        by = cy_m + uy * dr
        bix = int(math.floor((bx - x_min) / cell_size))
        biy = int(math.floor((by - y_min) / cell_size))
        if 0 <= bix < nx and 0 <= biy < ny:
            tot_cnt += 1
            if float(log_odds[biy, bix]) < free_lo_thresh:
                free_cnt += 1
    return (free_cnt / tot_cnt) if tot_cnt > 0 else 0.0


def point_in_obb(
    px: float,
    py: float,
    cx_m: float,
    cy_m: float,
    l_maj_m: float,
    l_min_m: float,
    angle_rad: float,
    pad: float = 0.25,
) -> bool:
    """Point-in-OBB check using Radar ISO PCA axis angle (`cos=along, sin=along`)."""
    dx = px - cx_m
    dy = py - cy_m
    ca, sa = math.cos(angle_rad), math.sin(angle_rad)
    u = abs(dx * ca + dy * sa)
    v = abs(-dx * sa + dy * ca)
    return (u <= 0.5 * l_maj_m + pad) and (v <= 0.5 * l_min_m + pad)


def obb_overlaps(
    px: float,
    py: float,
    ox: float,
    oy: float,
    o_maj: float,
    o_min: float,
    o_ori_deg: float,
    pad: float,
) -> bool:
    """Point-in-OBB check using track heading angle (0 deg = +Y fwd, CW+ toward +X)."""
    hdg = math.radians(o_ori_deg)
    ux_h, uy_h = math.sin(hdg), math.cos(hdg)
    dx = px - ox
    dy = py - oy
    hl = 0.5 * max(o_maj, 1.0) + pad
    hw = 0.5 * max(o_min, 0.8) + pad
    return abs(dx * ux_h + dy * uy_h) <= hl and abs(dx * uy_h - dy * ux_h) <= hw
