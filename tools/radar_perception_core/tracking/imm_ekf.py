"""
========================================================================================
Stage 2B-1: 6D 2-Model CV/CA IMM-EKF Linear Algebra (`tracking/imm_ekf.py`)
========================================================================================

WHAT THIS FILE DOES:
  Implements the 6-state Interacting Multiple Model Extended Kalman Filter (CV + CA)
  for dynamic radar tracks with exact ego-motion compensation and Joseph-form updates.

HOW IT WORKS:
  - State vector: `x = [px, py, vx_w, vy_w, ax_w, ay_w]` (world-frame velocity/accel
    expressed in instantaneous sensor axes — never suffers from 7D turn-rate omega
    Jacobian blowups!).
  - `imm_predict`: Mixes CV (model 0) & CA (model 1) via Markov matrix `PI`, applies
    `F, Q` (`build_cv_ca_F_Q`), and rotates/translates state + covariance into the new
    ego sensor frame (`ego_compensate_state`).
  - `imm_update_polar`: Updates directly in native polar radar coordinates `[r, theta, vr]`
    via exact 3x6 Jacobian `H` (`polar_measurement_model`) using the numerically stable
    Joseph form `(I - K*H) P (I - K*H)^T + K R K^T`, and updates mode probabilities `mu`.

HOW THIS DIFFERS FROM / EXCELS OVER THE OLD ONBOARD TI TLV3 TRACKER:
  - Old tracker: single-model constant-velocity/turn filter with Cartesian-approximated
    updates that lagged on hard braking/acceleration and diverged on ego turns.
  - Custom tracker: 2-model CV/CA IMM adapts instantaneously to braking/cut-ins,
    preserves exact polar range/azimuth uncertainty geometry, and compensates ego
    translation/yaw every 50 ms frame.

C++ MIRROR: `app/src/main/cpp/radar_perception_core/src/tracking/imm_ekf.cpp`
TUNING:     `tuning.py -> ImmEkfTuning`
========================================================================================
"""

from __future__ import annotations

import math
from typing import List, Optional, Tuple

import numpy as np

from ..data_models import EgoState
from ..tuning import DEFAULT_TUNING, ImmEkfTuning

_I6 = np.eye(6, dtype=np.float64)


def wrap_angle(a: float) -> float:
    return (a + math.pi) % (2.0 * math.pi) - math.pi


def sigmoid(x: float) -> float:
    if x >= 0.0:
        z = math.exp(-min(x, 30.0))
        return 1.0 / (1.0 + z)
    z = math.exp(max(x, -30.0))
    return z / (1.0 + z)


def build_cv_ca_F_Q(
    model_id: int,
    dt: float,
    tuning: Optional[ImmEkfTuning] = None,
) -> Tuple[np.ndarray, np.ndarray]:
    """Builds 6x6 state transition `F` and process noise `Q` for CV (0) or CA (1)."""
    t = tuning or DEFAULT_TUNING.imm
    dt2 = 0.5 * dt * dt
    F = np.eye(6, dtype=np.float64)
    F[0, 2] = dt
    F[1, 3] = dt
    if model_id == 0:
        F[4, 4] = t.cv_accel_decay
        F[5, 5] = t.cv_accel_decay
        q_ax = t.cv_sa_lat * t.cv_sa_lat
        q_ay = t.cv_sa_lon * t.cv_sa_lon
        G_x = np.array([dt2, dt, t.cv_g_accel], dtype=np.float64)
        Q = np.zeros((6, 6), dtype=np.float64)
        ix = (0, 2, 4)
        for a in range(3):
            for b in range(3):
                Q[ix[a], ix[b]] = G_x[a] * G_x[b] * q_ax
        iy = (1, 3, 5)
        for a in range(3):
            for b in range(3):
                Q[iy[a], iy[b]] = G_x[a] * G_x[b] * q_ay
    else:
        F[0, 4] = dt2
        F[1, 5] = dt2
        F[2, 4] = dt
        F[3, 5] = dt
        F[4, 4] = t.ca_accel_decay
        F[5, 5] = t.ca_accel_decay
        dt3 = (dt * dt * dt) / 6.0
        G_j = np.array([dt3, dt2, dt], dtype=np.float64)
        Q = np.zeros((6, 6), dtype=np.float64)
        ix = (0, 2, 4)
        for a in range(3):
            for b in range(3):
                Q[ix[a], ix[b]] = G_j[a] * G_j[b] * (t.ca_sj_lat * t.ca_sj_lat)
        iy = (1, 3, 5)
        for a in range(3):
            for b in range(3):
                Q[iy[a], iy[b]] = G_j[a] * G_j[b] * (t.ca_sj_lon * t.ca_sj_lon)
    return F, Q


def ego_compensate_state(
    x: np.ndarray,
    P: np.ndarray,
    ego: EgoState,
) -> Tuple[np.ndarray, np.ndarray]:
    """Transforms 6D sensor-frame track state & covariance by ego translation & rotation."""
    if ego.is_standstill:
        return x.copy(), P.copy()
    c = math.cos(ego.delta_yaw_rad)
    s = math.sin(ego.delta_yaw_rad)
    R2 = np.array([[c, s], [-s, c]], dtype=np.float64)
    R6 = np.zeros((6, 6), dtype=np.float64)
    R6[0:2, 0:2] = R2
    R6[2:4, 2:4] = R2
    R6[4:6, 4:6] = R2

    xn = x.copy()
    rx = xn[0] - ego.delta_x_m
    ry = xn[1] - ego.delta_y_m
    xn[0] = rx * c + ry * s
    xn[1] = -rx * s + ry * c
    vx, vy = xn[2], xn[3]
    xn[2] = vx * c + vy * s
    xn[3] = -vx * s + vy * c
    ax, ay = xn[4], xn[5]
    xn[4] = ax * c + ay * s
    xn[5] = -ax * s + ay * c
    Pn = R6 @ P @ R6.T
    return xn, Pn


def polar_measurement_model(
    x: np.ndarray,
    v_sens_x: float = 0.0,
    v_sens_y: float = 0.0,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Polar measurement model for world-velocity state `x = [px, py, vx_w, vy_w, ax_w, ay_w]`:
      `h(x) = [r, atan2(px, py), (px*(vx_w - v_sens_x) + py*(vy_w - v_sens_y)) / r]`
    and its exact 3x6 Jacobian `H = dh/dx`.
    """
    px, py = float(x[0]), float(x[1])
    vx_rel = float(x[2]) - v_sens_x
    vy_rel = float(x[3]) - v_sens_y
    r2 = px * px + py * py
    r = math.sqrt(max(r2, 1e-6))
    r3 = r2 * r if r2 > 1e-6 else 1e-6
    th = math.atan2(px, py)
    vr = (px * vx_rel + py * vy_rel) / r
    h = np.array([r, th, vr], dtype=np.float64)

    H = np.zeros((3, 6), dtype=np.float64)
    H[0, 0] = px / r
    H[0, 1] = py / r
    H[1, 0] = py / max(r2, 1e-6)
    H[1, 1] = -px / max(r2, 1e-6)
    dot_pv = px * vx_rel + py * vy_rel
    H[2, 0] = (vx_rel / r) - (px * dot_pv) / r3
    H[2, 1] = (vy_rel / r) - (py * dot_pv) / r3
    H[2, 2] = px / r
    H[2, 3] = py / r
    return h, H


def imm_fuse(
    x_models: List[np.ndarray],
    P_models: List[np.ndarray],
    mu: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray]:
    """Moment-matches the 2 IMM Gaussian modes into a single fused `(x_fused, P_fused)`."""
    w0, w1 = float(mu[0]), float(mu[1])
    xf = w0 * x_models[0] + w1 * x_models[1]
    d0 = x_models[0] - xf
    d1 = x_models[1] - xf
    Pf = w0 * (P_models[0] + np.outer(d0, d0)) + w1 * (P_models[1] + np.outer(d1, d1))
    return xf, 0.5 * (Pf + Pf.T)


def imm_predict(
    x_models: List[np.ndarray],
    P_models: List[np.ndarray],
    mu: np.ndarray,
    dt: float,
    ego: EgoState,
    PI: np.ndarray,
    tuning: Optional[ImmEkfTuning] = None,
) -> Tuple[List[np.ndarray], List[np.ndarray], np.ndarray]:
    """Runs IMM mixing + per-model CV/CA prediction + exact ego compensation."""
    t = tuning or DEFAULT_TUNING.imm
    c_bar = np.maximum(PI.T @ mu, 1e-6)
    x_mix: List[np.ndarray] = []
    P_mix: List[np.ndarray] = []
    for j in range(2):
        w0 = (PI[0, j] * mu[0]) / c_bar[j]
        w1 = (PI[1, j] * mu[1]) / c_bar[j]
        xm = w0 * x_models[0] + w1 * x_models[1]
        d0 = x_models[0] - xm
        d1 = x_models[1] - xm
        Pm = w0 * (P_models[0] + np.outer(d0, d0)) + w1 * (P_models[1] + np.outer(d1, d1))
        x_mix.append(xm)
        P_mix.append(Pm)

    new_x: List[np.ndarray] = []
    new_P: List[np.ndarray] = []
    for j in range(2):
        F, Q = build_cv_ca_F_Q(j, dt, t)
        xp = F @ x_mix[j]
        Pp = F @ P_mix[j] @ F.T + Q
        xp, Pp = ego_compensate_state(xp, Pp, ego)
        new_x.append(xp)
        new_P.append(0.5 * (Pp + Pp.T))

    new_mu = c_bar / np.sum(c_bar)
    return new_x, new_P, new_mu


def imm_update_polar(
    x_models: List[np.ndarray],
    P_models: List[np.ndarray],
    mu: np.ndarray,
    z_polar: np.ndarray,
    R_polar: np.ndarray,
    v_sens_x: float = 0.0,
    v_sens_y: float = 0.0,
    tuning: Optional[ImmEkfTuning] = None,
) -> Tuple[List[np.ndarray], List[np.ndarray], np.ndarray, float]:
    """Performs 2-model polar EKF Joseph update and returns `(x_models, P_models, mu, fused_nis)`."""
    t = tuning or DEFAULT_TUNING.imm
    likelihoods = np.zeros(2, dtype=np.float64)
    nis_models = np.zeros(2, dtype=np.float64)
    out_x: List[np.ndarray] = []
    out_P: List[np.ndarray] = []

    for j in range(2):
        x_p = x_models[j]
        P_p = P_models[j]
        h, H = polar_measurement_model(x_p, v_sens_x, v_sens_y)
        innov = z_polar - h
        innov[1] = wrap_angle(float(innov[1]))
        S = H @ P_p @ H.T + R_polar + 1e-5 * np.eye(3)
        try:
            S_inv = np.linalg.inv(S)
            det_S = max(float(np.linalg.det(S)), 1e-12)
        except np.linalg.LinAlgError:
            S_inv = np.linalg.pinv(S)
            det_S = 1e-6
        nis = float(innov @ S_inv @ innov)
        nis_models[j] = nis
        K = P_p @ H.T @ S_inv
        x_u = x_p + K @ innov
        IKH = _I6 - K @ H
        P_u = IKH @ P_p @ IKH.T + K @ R_polar @ K.T
        out_x.append(x_u)
        out_P.append(0.5 * (P_u + P_u.T))
        likelihoods[j] = math.exp(-0.5 * min(nis, 30.0)) / math.sqrt(det_S)

    post = mu * np.maximum(likelihoods, 1e-12)
    post_sum = float(np.sum(post))
    out_mu = mu
    if post_sum > 0.0:
        out_mu = np.clip(post / post_sum, t.mu_min, t.mu_max)
        out_mu /= float(np.sum(out_mu))
    fused_nis = float(out_mu[0] * nis_models[0] + out_mu[1] * nis_models[1])
    return out_x, out_P, out_mu, fused_nis
