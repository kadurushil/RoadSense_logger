"""
========================================================================================
Stage 0-A: Deterministic 2-Point Doppler RANSAC (`ego/doppler_ransac.py`)
========================================================================================

WHAT THIS FILE DOES:
  Estimates the radar sensor's instantaneous 2D ego velocity `(vx_right, vy_fwd)` and
  consensus `inlier_ratio` strictly from raw radar detections `(xr, yr, vr)`, with zero
  dependency on CAN or IMU.

HOW IT WORKS:
  1. Filters points to reliable range `[1.5m, 80.0m]` and converts to unit LOS vectors
     `(ux, uy) = (xr/R, yr/R)` where `vr_static = -(vx * ux + vy * uy)`.
  2. Evaluates two zero-cost seed hypotheses:
       - Hyp 0: Pure forward motion (`vx=0`, `vy = median(-vr / uy)`).
       - Hyp 1: Pure standstill (`vx=0, vy=0`).
  3. Evaluates deterministic strided 2-point pairs across up to 16 angularly separated
     points (`|det| >= 0.16`) — zero RNG so Python & C++17 match bit-for-bit.
  4. Refines the winning consensus inlier set via Tikhonov-regularized 2x2 least squares
     (`lat_reg=2.0`, `lon_reg=0.02`) to prevent lateral slip drift.

HOW THIS DIFFERS FROM / EXCELS OVER THE OLD ONBOARD TI TLV3 TRACKER:
  - The old TI MRR120 onboard tracker relied solely on raw VCU CAN TLV5 (which suffers
    from IIR lag during braking, unsigned wheel speed on some ECUs, and silent stuck-IMU
    faults) and had NO pure-radar ego-velocity estimator.
  - This solver gives 0 ms chirp-frame-exact ego velocity, works even when CAN/IMU are
    absent or frozen, and anchors our Grade-Safe ZUPT standstill lock.

C++ MIRROR: `app/src/main/cpp/radar_perception_core/src/ego/doppler_ransac.cpp`
TUNING:     `tuning.py -> EgoMotionTuning`
========================================================================================
"""

from __future__ import annotations

from typing import Optional, Tuple

import numpy as np

from ..tuning import DEFAULT_TUNING, EgoMotionTuning


def estimate_ego_doppler_ransac(
    xr: np.ndarray,
    yr: np.ndarray,
    vr: np.ndarray,
    inlier_thresh: Optional[float] = None,
    tuning: Optional[EgoMotionTuning] = None,
) -> Tuple[float, float, float]:
    """
    Deterministic 2-point Doppler RANSAC estimating `(vx_right, vy_fwd, inlier_ratio)`
    from static environment points under the radial velocity model:
        v_r = -(vx * sin(theta) + vy * cos(theta))
    """
    t = tuning or DEFAULT_TUNING.ego
    thresh = t.ransac_inlier_thresh_mps if inlier_thresh is None else inlier_thresh

    n = xr.size
    if n < t.ransac_min_points:
        return 0.0, 0.0, 0.0
    rr = np.hypot(xr, yr)
    ok = (rr >= t.ransac_min_range_m) & (rr <= t.ransac_max_range_m)
    if int(np.sum(ok)) < t.ransac_min_points:
        return 0.0, 0.0, 0.0
    ux = xr[ok] / rr[ok]
    uy = yr[ok] / rr[ok]
    v = vr[ok]
    m = v.size

    # Hypothesis 0: pure forward motion (vx = 0) median seed
    fwd = uy > t.ransac_fwd_uy_min
    best_vy = float(np.median(-v[fwd] / uy[fwd])) if np.any(fwd) else 0.0
    best_vy = float(np.clip(best_vy, t.ransac_vy_min_mps, t.ransac_vy_max_mps))
    best_vx = 0.0
    best_inl = np.abs(v + best_vy * uy) < thresh
    best_cnt = int(np.sum(best_inl))

    # Hypothesis 1: standstill seed (vx = 0, vy = 0)
    zero_inl = np.abs(v) < thresh
    zero_cnt = int(np.sum(zero_inl))
    if zero_cnt > best_cnt:
        best_cnt = zero_cnt
        best_inl = zero_inl
        best_vx, best_vy = 0.0, 0.0

    # Deterministic strided 2-point pairs across angularly separated points
    max_seeds = t.ransac_max_seed_samples
    stride = max(1, m // max_seeds)
    cand_idx = list(range(0, m, stride))[:max_seeds]
    k = len(cand_idx)
    for a in range(k):
        i = cand_idx[a]
        for b in range(a + 1, k):
            j = cand_idx[b]
            det = ux[i] * uy[j] - ux[j] * uy[i]
            if abs(det) < t.ransac_pair_det_min:
                continue
            cvx = (-v[i] * uy[j] + v[j] * uy[i]) / det
            cvy = (-ux[i] * v[j] + ux[j] * v[i]) / det
            if (
                abs(cvx) > t.ransac_vx_max_abs_mps
                or cvy < t.ransac_vy_min_mps
                or cvy > t.ransac_vy_max_mps
            ):
                continue
            inl = np.abs(v + cvx * ux + cvy * uy) < thresh
            cnt = int(np.sum(inl))
            if cnt > best_cnt:
                best_cnt = cnt
                best_inl = inl
                best_vx, best_vy = float(cvx), float(cvy)

    # Tikhonov-regularized 2x2 least squares on consensus inliers (strongly regularize lateral vx)
    if best_cnt >= t.ransac_min_ls_inliers:
        u_in = -ux[best_inl]
        v_in = -uy[best_inl]
        b_in = v[best_inl]
        a00 = float(np.dot(u_in, u_in)) + t.ransac_lat_reg
        a01 = float(np.dot(u_in, v_in))
        a11 = float(np.dot(v_in, v_in)) + t.ransac_lon_reg
        r0 = float(np.dot(u_in, b_in))
        r1 = float(np.dot(v_in, b_in))
        det2 = a00 * a11 - a01 * a01
        if abs(det2) > t.ransac_det2_min:
            best_vx = float(
                np.clip(
                    (a11 * r0 - a01 * r1) / det2,
                    -t.ransac_vx_max_abs_mps,
                    t.ransac_vx_max_abs_mps,
                )
            )
            best_vy = float(
                np.clip(
                    (-a01 * r0 + a00 * r1) / det2,
                    t.ransac_vy_min_mps,
                    t.ransac_vy_max_mps,
                )
            )
            best_cnt = int(np.sum(np.abs(v + best_vx * ux + best_vy * uy) < thresh))

    return best_vx, best_vy, float(best_cnt) / float(m)
