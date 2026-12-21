"""
========================================================================================
Stage 2B-2: 2D Polar + Doppler Range-Adaptive DBSCAN (`tracking/polar_dbscan.py`)
========================================================================================

WHAT THIS FILE DOES:
  Clusters unallocated dynamic radar points (points not claimed by any existing GTRACK
  track) into candidate birth clusters for new dynamic tracks.

HOW IT WORKS:
  1. Evaluates elliptical polar + Doppler adjacency:
       `(dR / eps_r)^2 + (dTheta / eps_theta(R))^2 + (dVr / eps_vr)^2 <= 1`
     where `eps_theta(R) = max(min_az_deg, atan2(veh_width_m, R))` widens naturally
     at close range and narrows at far range.
  2. Uses `min_pts = 2` (grounded in Phase 1 finding that cars beyond 15 m return a
     median of 2.0 points) plus optional single-point far-range birth (`R >= 18 m`,
     `excess_snr >= 0 dB`, `|world_vr| >= 1.6 m/s`, `|x| <= 8.5 m`) for fast vehicles.

HOW THIS DIFFERS FROM / EXCELS OVER THE OLD ONBOARD TI TLV3 TRACKER:
  - Old tracker: used 3D Cartesian DBSCAN (including noisy raw Z!) BEFORE tracking,
    which caused 20.5% overall / 28.3% far-field cluster shatter and imposed an 80-pt
    raw-SNR cap where bright signboards starved real vehicles.
  - Custom tracker: strictly 2D polar+Doppler (ZERO Z-axis shatter), runs ONLY on
    unclaimed points after GTRACK allocation, and has zero arbitrary point caps.

C++ MIRROR: `app/src/main/cpp/radar_perception_core/src/tracking/polar_dbscan.cpp`
TUNING:     `tuning.py -> PolarDbscanTuning`
========================================================================================
"""

from __future__ import annotations

import math
from typing import List, Optional

import numpy as np

from ..tuning import DEFAULT_TUNING, PolarDbscanTuning


def polar_dbscan_2d(
    range_m: np.ndarray,
    azimuth_rad: np.ndarray,
    world_vr_mps: np.ndarray,
    excess_snr_db: np.ndarray,
    eps_r_m: Optional[float] = None,
    min_az_deg: Optional[float] = None,
    veh_width_m: Optional[float] = None,
    eps_vr_mps: Optional[float] = None,
    min_pts: Optional[int] = None,
    allow_single_pt_far_birth: Optional[bool] = None,
    single_pt_min_range_m: Optional[float] = None,
    single_pt_min_excess_snr_db: Optional[float] = None,
    single_pt_min_abs_wvr_mps: Optional[float] = None,
    single_pt_max_abs_x_m: Optional[float] = None,
    tuning: Optional[PolarDbscanTuning] = None,
) -> List[List[int]]:
    """
    Clusters unallocated dynamic radar points in 2D polar + Doppler space.

    Returns:
      List of clusters, where each cluster is a list of local indices into the input arrays.
    """
    t = tuning or DEFAULT_TUNING.dbscan
    _eps_r = t.eps_r_m if eps_r_m is None else eps_r_m
    _min_az = t.min_az_deg if min_az_deg is None else min_az_deg
    _veh_w = t.veh_width_m if veh_width_m is None else veh_width_m
    _eps_vr = t.eps_vr_mps if eps_vr_mps is None else eps_vr_mps
    _min_pts = t.min_pts if min_pts is None else min_pts
    _allow_1pt = t.allow_single_pt_far_birth if allow_single_pt_far_birth is None else allow_single_pt_far_birth
    _1pt_r = t.single_pt_min_range_m if single_pt_min_range_m is None else single_pt_min_range_m
    _1pt_snr = t.single_pt_min_excess_snr_db if single_pt_min_excess_snr_db is None else single_pt_min_excess_snr_db
    _1pt_vr = t.single_pt_min_abs_wvr_mps if single_pt_min_abs_wvr_mps is None else single_pt_min_abs_wvr_mps
    _1pt_x = t.single_pt_max_abs_x_m if single_pt_max_abs_x_m is None else single_pt_max_abs_x_m

    n = range_m.size
    if n == 0:
        return []

    r = range_m.astype(np.float64)
    th = azimuth_rad.astype(np.float64)
    vr = world_vr_mps.astype(np.float64)
    snr = excess_snr_db.astype(np.float64)

    min_az_rad = math.radians(_min_az)
    eps_th = np.maximum(min_az_rad, np.arctan2(_veh_w, np.maximum(r, 2.0)))

    # Pairwise elliptical polar adjacency: (dR/eps_r)^2 + (dTheta/eps_theta(R))^2 + (dVr/eps_v)^2 <= 1
    dr = (r[:, None] - r[None, :]) / _eps_r
    dth_raw = th[:, None] - th[None, :]
    dth_raw = (dth_raw + math.pi) % (2.0 * math.pi) - math.pi
    eps_th_pair = 0.5 * (eps_th[:, None] + eps_th[None, :])
    dth = dth_raw / eps_th_pair
    dvr = (vr[:, None] - vr[None, :]) / _eps_vr

    adj = (dr * dr + dth * dth + dvr * dvr) <= 1.0
    counts = np.sum(adj, axis=1)
    is_core = counts >= _min_pts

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

    # Optional single-point birth for isolated fast far-field targets
    if _allow_1pt:
        for i in range(n):
            if visited[i]:
                continue
            lat_x = abs(r[i] * math.sin(th[i]))
            if (
                r[i] >= _1pt_r
                and lat_x <= _1pt_x
                and snr[i] >= _1pt_snr
                and abs(vr[i]) >= _1pt_vr
            ):
                clusters.append([i])

    return clusters
