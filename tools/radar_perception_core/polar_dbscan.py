"""
Stage 2B-2: Strictly 2D Sensor-Native Polar + Doppler Range-Adaptive DBSCAN (Plan #132).

Key Phase 1 Fixes Baked In:
  1. ZERO raw Z-axis usage (eliminates the 20.5% general / 28.3% far-field 3D DBSCAN shatter!).
  2. Elliptical polar neighborhood gate matching AWR1843 angular resolution:
         (dR / eps_r)^2 + (dTheta / eps_theta(R))^2 + (dVr / eps_v)^2 <= 1
     Prevents near-field over-merging and far-field splitting.
  3. min_pts = 2 (grounded in Phase 1 discovery that median cars beyond 15 m return 2.0 pts),
     plus single-point far-range high-SNR birth for isolated fast vehicles/VRUs (R >= 22 m).
  4. Zero 80-point raw-SNR cap so bright signboards never starve real targets.
"""

from __future__ import annotations

import math
from typing import List

import numpy as np


def polar_dbscan_2d(
    range_m: np.ndarray,
    azimuth_rad: np.ndarray,
    world_vr_mps: np.ndarray,
    excess_snr_db: np.ndarray,
    eps_r_m: float = 2.0,
    min_az_deg: float = 4.5,
    veh_width_m: float = 2.3,
    eps_vr_mps: float = 1.35,
    min_pts: int = 2,
    allow_single_pt_far_birth: bool = True,
    single_pt_min_range_m: float = 18.0,
    single_pt_min_excess_snr_db: float = 0.0,
    single_pt_min_abs_wvr_mps: float = 1.6,
    single_pt_max_abs_x_m: float = 8.5,
) -> List[List[int]]:
    """
    Clusters unallocated dynamic radar points in 2D polar + Doppler space.

    Returns:
      List of clusters, where each cluster is a list of local indices into the input arrays.
    """
    n = range_m.size
    if n == 0:
        return []

    r = range_m.astype(np.float64)
    th = azimuth_rad.astype(np.float64)
    vr = world_vr_mps.astype(np.float64)
    snr = excess_snr_db.astype(np.float64)

    min_az_rad = math.radians(min_az_deg)
    eps_th = np.maximum(min_az_rad, np.arctan2(veh_width_m, np.maximum(r, 2.0)))

    # Build pairwise elliptical polar adjacency (n <= 256 -> <0.1 ms)
    dr = (r[:, None] - r[None, :]) / eps_r_m
    dth_raw = th[:, None] - th[None, :]
    # Wrap azimuth delta to [-pi, pi]
    dth_raw = (dth_raw + math.pi) % (2.0 * math.pi) - math.pi
    eps_th_pair = 0.5 * (eps_th[:, None] + eps_th[None, :])
    dth = dth_raw / eps_th_pair
    dvr = (vr[:, None] - vr[None, :]) / eps_vr_mps

    adj = (dr * dr + dth * dth + dvr * dvr) <= 1.0
    counts = np.sum(adj, axis=1)
    is_core = counts >= min_pts

    visited = np.zeros(n, dtype=bool)
    clusters: List[List[int]] = []

    for i in range(n):
        if visited[i] or not is_core[i]:
            continue
        visited[i] = True
        comp: List[int] = [i]
        queue: List[int] = [i]
        q_head = 0
        while q_head < len(queue):
            curr = queue[q_head]
            q_head += 1
            if is_core[curr]:
                nbrs = np.flatnonzero(adj[curr] & (~visited))
                for nb in nbrs.tolist():
                    visited[nb] = True
                    comp.append(nb)
                    queue.append(nb)
        clusters.append(comp)

    # Optional single-point birth for isolated fast far-field cars / motorcycles (Phase 1: 1-2 pts > 25m)
    if allow_single_pt_far_birth:
        for i in range(n):
            if visited[i]:
                continue
            lat_x = abs(r[i] * math.sin(th[i]))
            if (
                r[i] >= single_pt_min_range_m
                and lat_x <= single_pt_max_abs_x_m
                and snr[i] >= single_pt_min_excess_snr_db
                and abs(vr[i]) >= single_pt_min_abs_wvr_mps
            ):
                clusters.append([i])

    return clusters
