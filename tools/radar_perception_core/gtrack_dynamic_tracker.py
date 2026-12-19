"""
Stage 2B: GTRACK Point-to-Track Allocation + 2-Model CV/CA IMM-EKF + Bayesian Existence (Plan #132).

Key Architectural Improvements Over Onboard TLV 3 Tracker:
  1. Direct Point-to-Track Polar Mahalanobis Allocation BEFORE DBSCAN:
     Existing tracks grab raw dynamic points directly—so a distant car returning even
     1 single point stays locked without splitting, coasting, or dropping!
  2. Clean 6D 2-Model IMM-EKF (CV + CA: [px, py, vx, vy, ax, ay]) with Joseph-form
     covariance updates and exact ego-motion compensation (no 7D omega Jacobian blowups).
  3. Bayesian Log-Odds Track Existence (IPDA-style) + Multi-Frame World Displacement Guard:
     Blocks tentative "moving" tracks that do not actually translate in world space
     (kills standstill +-1 Doppler-bin jitter and fluttering foliage dead!).
  4. Motion-Aligned Extent Estimation (smoothly aligns major/minor axes to velocity heading).
  5. Fixed 64-slot pool designed 1:1 for Phase 3 zero-GC Kotlin porting.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

import numpy as np

from .polar_dbscan import polar_dbscan_2d
from .profile import RadarSensorProfile
from .data_models import (
    CLUTTER_BUILDING,
    CLUTTER_FOLIAGE,
    CLUTTER_GUARDRAIL,
    CLUTTER_NOISE,
    CLUTTER_OBJECT,
    CLUTTER_OVERHEAD_SIGN,
    DYNAMIC_TID_START,
    MOTION_DYNAMIC,
    MULTIPATH_NONE,
    TRACK_STATE_COASTED,
    TRACK_STATE_CONFIRMED,
    TRACK_STATE_TENTATIVE,
    ZONE_BEYOND_STRUCTURE,
    ZONE_DRIVABLE_ROAD,
    ZONE_ROAD_BOUNDARY,
    EgoState,
    PointAnnotations,
    RoadCorridorState,
    TrackOutput,
)

MAX_DYNAMIC_TRACKS = 64
_I6 = np.eye(6, dtype=np.float64)


def _wrap_angle(a: float) -> float:
    return (a + math.pi) % (2.0 * math.pi) - math.pi


def _sigmoid(x: float) -> float:
    if x >= 0.0:
        z = math.exp(-min(x, 30.0))
        return 1.0 / (1.0 + z)
    z = math.exp(max(x, -30.0))
    return z / (1.0 + z)


@dataclass
class _DynamicSlot:
    active: bool = False
    tid: int = 0
    state: int = TRACK_STATE_TENTATIVE

    # 2-Model IMM states: model 0 = CV, model 1 = CA; state = [px, py, vx, vy, ax, ay]
    x_fused: np.ndarray = field(default_factory=lambda: np.zeros(6, dtype=np.float64))
    P_fused: np.ndarray = field(default_factory=lambda: np.eye(6, dtype=np.float64))
    x_models: List[np.ndarray] = field(default_factory=lambda: [np.zeros(6), np.zeros(6)])
    P_models: List[np.ndarray] = field(default_factory=lambda: [np.eye(6), np.eye(6)])
    mu: np.ndarray = field(default_factory=lambda: np.array([0.6, 0.4], dtype=np.float64))

    # Bayesian existence & displacement guard (world-frame anchor warped each frame)
    log_odds_exist: float = 0.0
    birth_x_warped: float = 0.0
    birth_y_warped: float = 0.0
    max_world_disp_m: float = 0.0

    # Extent & telemetry
    major_size: float = 1.6
    minor_size: float = 1.2
    orientation_deg: float = 0.0
    excess_snr_ema: float = 0.0
    age: int = 0
    hits: int = 0
    misses: int = 0
    last_num_pts: int = 0
    last_point_indices: Tuple[int, ...] = ()
    # Sensor-frame Doppler vs. geometric dR/dt consistency (catches angle-FFT sidelobe ghosts)
    prev_meas_r: float = -1.0
    prev_meas_vr: float = 0.0
    steps_since_hit: int = 0
    cum_dr_meas: float = 0.0
    cum_dr_dop: float = 0.0
    dop_cons_dur_s: float = 0.0
    # True when born from Static-to-Dynamic cross-cell promotion (perpendicular zero-Doppler VRU)
    is_promoted_crossing: bool = False
    stationary_streak: int = 0
    promoted_no_dyn_streak: int = 0


class GtrackDynamicTracker:
    """Zero-SciPy GTRACK-style dynamic extended-object multi-target tracker."""

    def __init__(self, profile: RadarSensorProfile) -> None:
        self.profile = profile
        self._slots: List[_DynamicSlot] = [_DynamicSlot() for _ in range(MAX_DYNAMIC_TRACKS)]
        self._next_tid: int = DYNAMIC_TID_START
        # IMM Markov transition matrix (CV <-> CA)
        self._PI = np.array([[0.94, 0.06], [0.10, 0.90]], dtype=np.float64)

    def reset(self) -> None:
        for s in self._slots:
            s.active = False
        self._next_tid = DYNAMIC_TID_START

    # ------------------------------------------------------------------
    # IMM-EKF Linear Algebra (explicit 6x6 / 3x3 for Kotlin 1:1 porting)
    # ------------------------------------------------------------------
    @staticmethod
    def _build_F_Q(model_id: int, dt: float) -> Tuple[np.ndarray, np.ndarray]:
        dt2 = 0.5 * dt * dt
        F = np.eye(6, dtype=np.float64)
        F[0, 2] = dt
        F[1, 3] = dt
        if model_id == 0:
            # CV: damp acceleration rapidly toward 0
            F[4, 4] = 0.4
            F[5, 5] = 0.4
            sa_lat = 0.55
            sa_lon = 1.20
            q_ax = sa_lat * sa_lat
            q_ay = sa_lon * sa_lon
            G_x = np.array([dt2, dt, 0.2], dtype=np.float64)
            Q = np.zeros((6, 6), dtype=np.float64)
            # X block (0, 2, 4)
            ix = (0, 2, 4)
            for a in range(3):
                for b in range(3):
                    Q[ix[a], ix[b]] = G_x[a] * G_x[b] * q_ax
            # Y block (1, 3, 5)
            iy = (1, 3, 5)
            for a in range(3):
                for b in range(3):
                    Q[iy[a], iy[b]] = G_x[a] * G_x[b] * q_ay
        else:
            # CA: constant acceleration with gentle jerk noise
            F[0, 4] = dt2
            F[1, 5] = dt2
            F[2, 4] = dt
            F[3, 5] = dt
            F[4, 4] = 0.92
            F[5, 5] = 0.92
            sj_lat = 0.65
            sj_lon = 1.80
            dt3 = (dt * dt * dt) / 6.0
            G_j = np.array([dt3, dt2, dt], dtype=np.float64)
            Q = np.zeros((6, 6), dtype=np.float64)
            ix = (0, 2, 4)
            for a in range(3):
                for b in range(3):
                    Q[ix[a], ix[b]] = G_j[a] * G_j[b] * (sj_lat * sj_lat)
            iy = (1, 3, 5)
            for a in range(3):
                for b in range(3):
                    Q[iy[a], iy[b]] = G_j[a] * G_j[b] * (sj_lon * sj_lon)
        return F, Q

    @staticmethod
    def _ego_compensate_state(
        x: np.ndarray,
        P: np.ndarray,
        ego: EgoState,
    ) -> Tuple[np.ndarray, np.ndarray]:
        """Transforms 6D sensor-frame track state & covariance by ego translation & rotation."""
        if ego.is_standstill:
            return x.copy(), P.copy()
        c = math.cos(ego.delta_yaw_rad)
        s = math.sin(ego.delta_yaw_rad)
        # CW rotation by -delta_yaw for Radar ISO (+X right, +Y fwd, CCW+ yaw)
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

    @staticmethod
    def _polar_h_and_H(
        x: np.ndarray,
        v_sens_x: float = 0.0,
        v_sens_y: float = 0.0,
    ) -> Tuple[np.ndarray, np.ndarray]:
        """
        Polar measurement model for world-velocity state x = [px, py, vx_w, vy_w, ax_w, ay_w]:
          h(x) = [r, atan2(px, py), (px*(vx_w - v_sens_x) + py*(vy_w - v_sens_y)) / r]
        and its exact 3x6 Jacobian H = dh/dx.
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

    def _predict_slot(self, slot: _DynamicSlot, dt: float, ego: EgoState) -> None:
        # 1. IMM interaction / mixing
        c_bar = self._PI.T @ slot.mu  # shape (2,)
        c_bar = np.maximum(c_bar, 1e-6)
        x_mix: List[np.ndarray] = []
        P_mix: List[np.ndarray] = []
        for j in range(2):
            w0 = (self._PI[0, j] * slot.mu[0]) / c_bar[j]
            w1 = (self._PI[1, j] * slot.mu[1]) / c_bar[j]
            xm = w0 * slot.x_models[0] + w1 * slot.x_models[1]
            d0 = slot.x_models[0] - xm
            d1 = slot.x_models[1] - xm
            Pm = w0 * (slot.P_models[0] + np.outer(d0, d0)) + w1 * (slot.P_models[1] + np.outer(d1, d1))
            x_mix.append(xm)
            P_mix.append(Pm)

        # 2. Per-model ego-compensated prediction
        for j in range(2):
            F, Q = self._build_F_Q(j, dt)
            xp = F @ x_mix[j]
            Pp = F @ P_mix[j] @ F.T + Q
            xp, Pp = self._ego_compensate_state(xp, Pp, ego)
            slot.x_models[j] = xp
            slot.P_models[j] = 0.5 * (Pp + Pp.T)

        slot.mu = c_bar / np.sum(c_bar)
        self._fuse_imm(slot)

        # Warp birth anchor into new sensor frame to measure true world displacement
        if not ego.is_standstill:
            c = math.cos(ego.delta_yaw_rad)
            s = math.sin(ego.delta_yaw_rad)
            rx = slot.birth_x_warped - ego.delta_x_m
            ry = slot.birth_y_warped - ego.delta_y_m
            slot.birth_x_warped = rx * c + ry * s
            slot.birth_y_warped = -rx * s + ry * c

    @staticmethod
    def _fuse_imm(slot: _DynamicSlot) -> None:
        w0, w1 = float(slot.mu[0]), float(slot.mu[1])
        xf = w0 * slot.x_models[0] + w1 * slot.x_models[1]
        d0 = slot.x_models[0] - xf
        d1 = slot.x_models[1] - xf
        Pf = w0 * (slot.P_models[0] + np.outer(d0, d0)) + w1 * (slot.P_models[1] + np.outer(d1, d1))
        slot.x_fused = xf
        slot.P_fused = 0.5 * (Pf + Pf.T)

    def _update_slot_polar(
        self,
        slot: _DynamicSlot,
        z_polar: np.ndarray,
        R_polar: np.ndarray,
        v_sens_x: float = 0.0,
        v_sens_y: float = 0.0,
    ) -> float:
        """Performs 2-model polar EKF Joseph update and returns fused NIS (chi2_3)."""
        likelihoods = np.zeros(2, dtype=np.float64)
        nis_models = np.zeros(2, dtype=np.float64)
        for j in range(2):
            x_p = slot.x_models[j]
            P_p = slot.P_models[j]
            h, H = self._polar_h_and_H(x_p, v_sens_x, v_sens_y)
            innov = z_polar - h
            innov[1] = _wrap_angle(float(innov[1]))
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
            slot.x_models[j] = x_u
            slot.P_models[j] = 0.5 * (P_u + P_u.T)
            likelihoods[j] = math.exp(-0.5 * min(nis, 30.0)) / math.sqrt(det_S)

        post = slot.mu * np.maximum(likelihoods, 1e-12)
        post_sum = float(np.sum(post))
        if post_sum > 0.0:
            slot.mu = np.clip(post / post_sum, 0.02, 0.98)
            slot.mu /= float(np.sum(slot.mu))
        self._fuse_imm(slot)
        return float(slot.mu[0] * nis_models[0] + slot.mu[1] * nis_models[1])

    def _spawn_track(
        self,
        px: float,
        py: float,
        vx: float,
        vy: float,
        major: float,
        minor: float,
        excess_snr: float,
        pt_indices: Sequence[int],
        from_promotion: bool = False,
        vr_birth: float = 0.0,
    ) -> Optional[_DynamicSlot]:
        free_slot: Optional[_DynamicSlot] = None
        for s in self._slots:
            if not s.active:
                free_slot = s
                break
        if free_slot is None:
            return None

        tid = self._next_tid
        self._next_tid += 1
        if self._next_tid >= 9999:
            self._next_tid = DYNAMIC_TID_START

        x0 = np.array([px, py, vx, vy, 0.0, 0.0], dtype=np.float64)
        P0 = np.diag([0.7, 0.7, 2.5, 2.0, 1.0, 1.8]).astype(np.float64)

        free_slot.active = True
        free_slot.tid = tid
        free_slot.state = TRACK_STATE_TENTATIVE
        free_slot.x_fused = x0.copy()
        free_slot.P_fused = P0.copy()
        free_slot.x_models = [x0.copy(), x0.copy()]
        free_slot.P_models = [P0.copy(), P0.copy()]
        free_slot.mu = np.array([0.65, 0.35], dtype=np.float64)
        free_slot.log_odds_exist = 0.6 if from_promotion else 0.0
        free_slot.birth_x_warped = px
        free_slot.birth_y_warped = py
        free_slot.max_world_disp_m = 1.2 if from_promotion else 0.0
        free_slot.major_size = max(major, 1.2)
        free_slot.minor_size = max(minor, 0.9)
        free_slot.orientation_deg = math.degrees(math.atan2(vx, vy)) if math.hypot(vx, vy) > 0.5 else 0.0
        free_slot.excess_snr_ema = excess_snr
        free_slot.age = 1
        free_slot.hits = 2 if from_promotion else 1
        free_slot.misses = 0
        free_slot.last_num_pts = len(pt_indices)
        free_slot.last_point_indices = tuple(pt_indices)
        free_slot.prev_meas_r = -1.0 if from_promotion else math.hypot(px, py)
        free_slot.prev_meas_vr = vr_birth
        free_slot.steps_since_hit = 0
        free_slot.cum_dr_meas = 0.0
        free_slot.cum_dr_dop = 0.0
        free_slot.dop_cons_dur_s = 0.0
        free_slot.is_promoted_crossing = from_promotion
        free_slot.stationary_streak = 0
        free_slot.promoted_no_dyn_streak = 0
        return free_slot

    @staticmethod
    def _classify_static_overlap(
        px: float,
        py: float,
        road_corridor: Optional[RoadCorridorState],
        static_tracks: Sequence[TrackOutput],
        occ_log_odds: Optional[np.ndarray],
        occ_hits: Optional[np.ndarray],
        occ_cell_class: Optional[np.ndarray],
    ) -> int:
        """
        Checks DOGMa / SceneAnalyzer / S* consensus at (px, py):
          2 = Architectural Static Structure (WALL / BUILDING / FOLIAGE_CURB / POLE_EXEMPT / BEYOND_STRUCTURE)
          1 = Confirmed Road Static Object (S* hits>=4 / HARD_GUARD / ROAD_OBJECT / ROAD_BOUNDARY / mature DOGMa cell)
          0 = Clear (open road)
        """
        level = 0
        if road_corridor is not None:
            b_ix = int(math.floor((px + 30.0) / 0.5))
            b_iy = int(math.floor(py / 0.5))
            if 0 <= b_iy < road_corridor.zone_grid.shape[0] and 0 <= b_ix < road_corridor.zone_grid.shape[1]:
                z = int(road_corridor.zone_grid[b_iy, b_ix])
                if z == ZONE_BEYOND_STRUCTURE:
                    return 2
                if z == ZONE_ROAD_BOUNDARY:
                    level = max(level, 1)
                if occ_cell_class is not None:
                    cc = int(occ_cell_class[b_iy, b_ix])
                    if cc in (CLUTTER_GUARDRAIL, CLUTTER_BUILDING, CLUTTER_FOLIAGE, CLUTTER_OVERHEAD_SIGN):
                        return 2
                if occ_log_odds is not None and occ_hits is not None:
                    if float(occ_log_odds[b_iy, b_ix]) >= 3.0 and float(occ_hits[b_iy, b_ix]) >= 3.5:
                        level = max(level, 1)

            for s in road_corridor.detected_structures:
                dx = px - s.cx_m
                dy = py - s.cy_m
                if s.label == "POLE_EXEMPT":
                    if (dx * dx + dy * dy) <= (1.25 * 1.25):
                        return 2
                elif s.label in ("WALL", "BUILDING", "FOLIAGE_CURB"):
                    ca, sa = math.cos(s.angle_rad), math.sin(s.angle_rad)
                    u = abs(dx * ca + dy * sa)
                    v = abs(-dx * sa + dy * ca)
                    if u <= (0.5 * s.l_maj_m + 0.55) and v <= (0.5 * s.l_min_m + 0.55):
                        return 2
                elif s.label in ("HARD_GUARD", "ROAD_OBJECT"):
                    ca, sa = math.cos(s.angle_rad), math.sin(s.angle_rad)
                    u = abs(dx * ca + dy * sa)
                    v = abs(-dx * sa + dy * ca)
                    if u <= (0.5 * s.l_maj_m + 0.45) and v <= (0.5 * s.l_min_m + 0.45):
                        level = max(level, 1)

        for st in static_tracks:
            if st.hits < 4:
                continue
            r_s = max(0.5 * st.major_size, 1.2) + 0.45
            if math.hypot(px - st.x, py - st.y) <= r_s:
                level = max(level, 1)
                break
        return level

    def update(
        self,
        xr: np.ndarray,
        yr: np.ndarray,
        vr: np.ndarray,
        snr_db: np.ndarray,
        annotations: PointAnnotations,
        ego: EgoState,
        dt_s: float,
        static_promotions: Sequence[Tuple[float, float, float, float]] = (),
        road_corridor: Optional[RoadCorridorState] = None,
        static_tracks: Sequence[TrackOutput] = (),
        occ_log_odds: Optional[np.ndarray] = None,
        occ_hits: Optional[np.ndarray] = None,
        occ_cell_class: Optional[np.ndarray] = None,
    ) -> List[TrackOutput]:
        """Executes one GTRACK cycle: Predict -> Point Allocation -> IMM Update -> Polar DBSCAN Birth."""
        dt = float(np.clip(dt_s, 0.005, 0.25))

        # 1. Predict all active tracks with exact ego compensation
        active_slots: List[_DynamicSlot] = []
        for s in self._slots:
            if s.active:
                self._predict_slot(s, dt, ego)
                active_slots.append(s)

        # Priority order: Confirmed first (by age desc), then Tentative (by hits desc)
        active_slots.sort(
            key=lambda s: (1 if s.state in (TRACK_STATE_CONFIRMED, TRACK_STATE_COASTED) else 0, s.age, s.hits),
            reverse=True,
        )

        # Sensor translational velocity in instantaneous sensor axes (includes mount lever arm)
        v_sens_x = ego.vx_right_mps - ego.yaw_rate_radps * self.profile.mount_y_fwd_m
        v_sens_y = ego.vy_fwd_mps + ego.yaw_rate_radps * self.profile.mount_x_right_m

        # 2. Eligible dynamic non-multipath, non-noise points (excludes 0.6 m bumper self-reflection!)
        dyn_mask = (
            (annotations.motion_class == MOTION_DYNAMIC)
            & (annotations.multipath_flag == MULTIPATH_NONE)
            & (annotations.clutter_hint != CLUTTER_NOISE)
        )
        dyn_indices = np.flatnonzero(dyn_mask)
        n_dyn = dyn_indices.size

        # Precompute polar predicted state + inverse innovation covariance per active slot
        slot_alloc: List[List[int]] = [[] for _ in range(len(active_slots))]
        pt_claimed = np.zeros(n_dyn, dtype=bool)

        if n_dyn > 0 and active_slots:
            d_r = annotations.range_m[dyn_indices].astype(np.float64)
            d_th = annotations.azimuth_rad[dyn_indices].astype(np.float64)
            d_vr = vr[dyn_indices].astype(np.float64)

            best_slot_for_pt = np.full(n_dyn, -1, dtype=np.int32)
            best_cost_for_pt = np.full(n_dyn, np.inf, dtype=np.float64)

            for s_i, slot in enumerate(active_slots):
                is_conf = slot.state in (TRACK_STATE_CONFIRMED, TRACK_STATE_COASTED)
                h_pred, H = self._polar_h_and_H(slot.x_fused, v_sens_x, v_sens_y)
                pr, pth, pvr = float(h_pred[0]), float(h_pred[1]), float(h_pred[2])
                if pr < 0.5 or pr > 110.0:
                    continue

                var_r, var_th, var_vr = self.profile.polar_measurement_variances(pr, pth, slot.excess_snr_ema)
                # Inflate polar gate slightly by object physical extent
                ext_r = 0.5 * slot.major_size
                ext_th = math.atan2(0.5 * max(slot.minor_size, 1.2), max(pr, 2.0))
                R_gate = np.diag([var_r + ext_r * ext_r, var_th + ext_th * ext_th, var_vr + 0.35])
                S = H @ slot.P_fused @ H.T + R_gate + 1e-5 * np.eye(3)
                try:
                    S_inv = np.linalg.inv(S)
                except np.linalg.LinAlgError:
                    continue

                chi2_lim = 16.0 if is_conf else 10.5
                max_dr = 3.8 if is_conf else 2.6
                max_dth = max(math.radians(5.0), math.atan2(2.2 if is_conf else 1.5, max(pr, 2.0)))
                max_dvr = 2.8 if is_conf else 2.0

                dr = d_r - pr
                dth = (d_th - pth + math.pi) % (2.0 * math.pi) - math.pi
                dvr = d_vr - pvr

                hard_ok = (np.abs(dr) <= max_dr) & (np.abs(dth) <= max_dth) & (np.abs(dvr) <= max_dvr)
                cand_k = np.flatnonzero(hard_ok)
                if cand_k.size == 0:
                    continue

                innovs = np.column_stack([dr[cand_k], dth[cand_k], dvr[cand_k]])  # (K, 3)
                d2 = np.einsum("ki,ij,kj->k", innovs, S_inv, innovs)
                # Confirmed tracks receive a mild preference over tentative tracks
                priority_bias = 0.0 if is_conf else 2.5

                for loc_idx, m2 in zip(cand_k.tolist(), d2.tolist()):
                    if m2 <= chi2_lim:
                        cost = m2 + priority_bias
                        if cost < best_cost_for_pt[loc_idx]:
                            best_cost_for_pt[loc_idx] = cost
                            best_slot_for_pt[loc_idx] = s_i

            for loc_i in range(n_dyn):
                s_i = int(best_slot_for_pt[loc_i])
                if s_i >= 0:
                    pt_claimed[loc_i] = True
                    slot_alloc[s_i].append(int(dyn_indices[loc_i]))

        # 2B. Zero-Doppler Crossing VRU Association Fallback (Scenario 7: S14373 @ 2.1 m/s)
        # Only runs at slow/creep ego speeds (<= 4.0 m/s) and strictly inside ZONE_DRIVABLE_ROAD!
        ego_spd_now = math.hypot(ego.vx_right_mps, ego.vy_fwd_mps)
        promoted_needing_pts = [
            (s_i, slot)
            for s_i, slot in enumerate(active_slots)
            if slot.is_promoted_crossing and not slot_alloc[s_i]
        ]
        if promoted_needing_pts and ego_spd_now <= 4.0:
            zd_mask = (
                (annotations.motion_class != MOTION_DYNAMIC)
                & (annotations.multipath_flag == MULTIPATH_NONE)
                & (annotations.clutter_hint == CLUTTER_OBJECT)
                & (annotations.scene_zone == ZONE_DRIVABLE_ROAD)
            )
            zd_indices = np.flatnonzero(zd_mask)
            if zd_indices.size > 0:
                zx = xr[zd_indices].astype(np.float64)
                zy = yr[zd_indices].astype(np.float64)
                for s_i, slot in promoted_needing_pts:
                    px_s, py_s = float(slot.x_fused[0]), float(slot.x_fused[1])
                    if abs(px_s) > 8.0 or py_s < 0.8 or py_s > 35.0:
                        continue
                    dist2 = (zx - px_s) ** 2 + (zy - py_s) ** 2
                    near_k = np.flatnonzero(dist2 <= 1.25 * 1.25)
                    if near_k.size > 0:
                        slot_alloc[s_i].extend(zd_indices[near_k].tolist())

        # 3. Update allocated tracks & coast missed tracks
        for s_i, slot in enumerate(active_slots):
            pts_global = slot_alloc[s_i]
            slot.age += 1
            slot.steps_since_hit += 1
            if pts_global:
                idx_arr = np.asarray(pts_global, dtype=np.int32)
                n_p = idx_arr.size

                # Linear-SNR weighted polar group centroid
                s_lin = np.power(10.0, np.clip(snr_db[idx_arr].astype(np.float64), 0.0, 45.0) / 10.0)
                w = s_lin / max(float(np.sum(s_lin)), 1e-9)

                r_c = float(np.sum(w * annotations.range_m[idx_arr]))
                # Circular mean for azimuth
                th_pts = annotations.azimuth_rad[idx_arr].astype(np.float64)
                th_c = math.atan2(float(np.sum(w * np.sin(th_pts))), float(np.sum(w * np.cos(th_pts))))
                vr_c = float(np.sum(w * vr[idx_arr]))
                ex_snr_c = float(np.mean(annotations.excess_snr_db[idx_arr]))

                var_r, var_th, var_vr = self.profile.polar_measurement_variances(r_c, th_c, ex_snr_c)
                inv_sqrt_n = 1.0 / math.sqrt(float(n_p))
                disp_r = float(np.var(annotations.range_m[idx_arr])) if n_p >= 2 else 0.0
                disp_th = float(np.var(th_pts)) if n_p >= 2 else 0.0
                disp_vr = float(np.var(vr[idx_arr])) if n_p >= 2 else 0.0
                R_eff = np.diag(
                    [
                        var_r * inv_sqrt_n + 0.35 * disp_r,
                        var_th * inv_sqrt_n + 0.35 * disp_th,
                        var_vr * inv_sqrt_n + 0.35 * disp_vr,
                    ]
                )

                vx_before = float(slot.x_fused[2])
                nis = self._update_slot_polar(
                    slot,
                    np.array([r_c, th_c, vr_c], dtype=np.float64),
                    R_eff,
                    v_sens_x=v_sens_x,
                    v_sens_y=v_sens_y,
                )

                # Clamp single-hit lateral velocity spikes (prevents phantom crossing tracks)
                dvx = float(slot.x_fused[2]) - vx_before
                max_dvx = 1.35 if (slot.hits <= 5 or n_p == 1) else 2.6
                if abs(dvx) > max_dvx:
                    vx_cap = vx_before + math.copysign(max_dvx, dvx)
                    for j_m in range(2):
                        slot.x_models[j_m][2] = vx_cap
                        slot.x_models[j_m][4] = float(np.clip(slot.x_models[j_m][4], -2.5, 2.5))
                    self._fuse_imm(slot)

                slot.hits += 1
                slot.misses = 0
                slot.last_num_pts = n_p
                slot.last_point_indices = tuple(pts_global)
                slot.excess_snr_ema = 0.3 * ex_snr_c + 0.7 * slot.excess_snr_ema

                # Range-rate (dR/dt) vs. Doppler consistency & Angle-FFT sidelobe wall rejection
                if slot.prev_meas_r > 0.0 and 1 <= slot.steps_since_hit <= 3:
                    dt_cons = slot.steps_since_hit * dt
                    slot.cum_dr_meas += r_c - slot.prev_meas_r
                    slot.cum_dr_dop += 0.5 * (slot.prev_meas_vr + vr_c) * dt_cons
                    slot.dop_cons_dur_s += dt_cons
                slot.prev_meas_r = r_c
                slot.prev_meas_vr = vr_c
                slot.steps_since_hit = 0

                is_sidelobe_viol = False
                sidelobe_suspect = False
                rate_err = 0.0
                if slot.dop_cons_dur_s >= 0.09 and slot.hits >= 3:
                    v_geom = slot.cum_dr_meas / slot.dop_cons_dur_s
                    v_dop = slot.cum_dr_dop / slot.dop_cons_dur_s
                    rate_err = abs(v_geom - v_dop)
                    abs_az_deg = abs(math.degrees(th_c))
                    ego_spd_xy = math.hypot(v_sens_x, v_sens_y)
                    # Wait until 0.30s / >=6 hits before universal breakdown kill so bumper-to-windshield
                    # scatter hops on real on-axis cars never churn; stricter on |az|>=20 sidelobes.
                    if slot.dop_cons_dur_s >= 0.45 and slot.hits >= 6 and abs(v_dop) > 1.5:
                        if rate_err > max(2.8, 0.55 * abs(v_dop)):
                            is_sidelobe_viol = True
                    # TI unwindowed 8-ant angle-FFT sidelobe (|az|>54 deg wall mapped onto +-20..50 deg ray)
                    if not is_sidelobe_viol and abs_az_deg >= 20.0 and ego_spd_xy >= 2.5 and v_dop < -0.5:
                        sin_m = math.sin(th_c)
                        sgn_a = 1.0 if th_c >= 0.0 else -1.0
                        sidelobe_wall_match = False
                        for d_sin in (0.375, 0.625, 0.28):
                            sin_w = sin_m + sgn_a * d_sin
                            if abs(sin_w) <= 0.995:
                                th_w = math.asin(sin_w)
                                vr_w = -(v_sens_x * math.sin(th_w) + v_sens_y * math.cos(th_w))
                                if abs(vr_c - vr_w) <= max(1.1, 0.35 * abs(vr_w)):
                                    sidelobe_wall_match = True
                                    break
                        if sidelobe_wall_match and (rate_err >= 1.10 or abs(v_geom) <= 0.55 * abs(v_dop)):
                            sidelobe_suspect = True
                            if slot.hits >= 5 and slot.dop_cons_dur_s >= 0.25:
                                is_sidelobe_viol = True
                if is_sidelobe_viol:
                    slot.active = False
                    continue

                # Bayesian log-odds existence boost
                snr_bonus = float(np.clip(0.12 * ex_snr_c, -0.35, 0.55))
                nis_bonus = 0.55 if nis < 9.0 else 0.25
                slot.log_odds_exist = min(6.0, slot.log_odds_exist + 0.85 + nis_bonus + snr_bonus)

                # Track RAW MEASURED world displacement since birth (100% immune to BPM Doppler pull!)
                meas_x = r_c * math.sin(th_c)
                meas_y = r_c * math.cos(th_c)
                disp_w = math.hypot(
                    meas_x - slot.birth_x_warped,
                    meas_y - slot.birth_y_warped,
                )
                if disp_w > slot.max_world_disp_m:
                    slot.max_world_disp_m = disp_w

                # Motion-aligned extent update (using world-frame velocity heading)
                vx_w, vy_w = float(slot.x_fused[2]), float(slot.x_fused[3])
                world_spd = math.hypot(vx_w, vy_w)
                if world_spd > 0.8:
                    slot.orientation_deg = math.degrees(math.atan2(vx_w, vy_w))
                if n_p >= 2:
                    px_g = xr[idx_arr].astype(np.float64)
                    py_g = yr[idx_arr].astype(np.float64)
                    hdg = math.radians(slot.orientation_deg)
                    # Project onto heading (along) & perpendicular (across)
                    ux_h, uy_h = math.sin(hdg), math.cos(hdg)
                    along = (px_g - float(slot.x_fused[0])) * ux_h + (py_g - float(slot.x_fused[1])) * uy_h
                    across = (px_g - float(slot.x_fused[0])) * uy_h - (py_g - float(slot.x_fused[1])) * ux_h
                    meas_maj = float(np.clip(np.max(along) - np.min(along) + 0.8, 1.0, 12.0))
                    meas_min = float(np.clip(np.max(across) - np.min(across) + 0.6, 0.8, 4.0))
                    slot.major_size = 0.20 * meas_maj + 0.80 * slot.major_size
                    slot.minor_size = 0.20 * meas_min + 0.80 * slot.minor_size

                # Lifecycle confirmation with STRICT Physical Displacement Consistency Guard
                # (kills +-15.18 m/s BPM Doppler-aliased stationary walls & standstill jitter 100%)
                p_exist = _sigmoid(slot.log_odds_exist)
                if slot.state == TRACK_STATE_TENTATIVE:
                    elapsed_s = max(slot.age * dt, 0.15)
                    disp_rate = slot.max_world_disp_m / elapsed_s
                    # Must physically translate in world space AND match Doppler speed order-of-magnitude
                    dop_consistent = (disp_rate >= 0.24 * min(world_spd, 16.0)) or (slot.max_world_disp_m >= 1.8)
                    on_boundary = False
                    if road_corridor is not None:
                        b_ix = int(math.floor((meas_x - (-30.0)) / 0.5))
                        b_iy = int(math.floor((meas_y - 0.0) / 0.5))
                        if 0 <= b_iy < road_corridor.zone_grid.shape[0] and 0 <= b_ix < road_corridor.zone_grid.shape[1]:
                            on_boundary = int(road_corridor.zone_grid[b_iy, b_ix]) == ZONE_ROAD_BOUNDARY
                    min_hits_conf = 8 if on_boundary else (6 if (sidelobe_suspect or rate_err > 1.35) else 4)
                    disp_req = 1.80 if on_boundary else 0.60
                    hits_ok = (slot.hits >= min_hits_conf) or (
                        not sidelobe_suspect and not on_boundary and rate_err <= 1.35 and slot.hits >= 3 and slot.max_world_disp_m >= 1.0
                    )
                    lat_ok = (abs(vx_w) <= 2.2) or (slot.hits >= 5 and abs(vx_w) <= 6.5 and slot.dop_cons_dur_s >= 0.25)
                    if hits_ok and lat_ok and p_exist >= 0.74 and slot.max_world_disp_m >= disp_req and dop_consistent:
                        slot.state = TRACK_STATE_CONFIRMED
                elif slot.state == TRACK_STATE_COASTED:
                    slot.state = TRACK_STATE_CONFIRMED

                # Promoted-Crossing Self-Correction Guard: if a promoted track receives no MOTION_DYNAMIC
                # points and sits with low world speed (< 0.75 m/s) or no displacement, kill it rapidly!
                has_real_dyn = bool(np.any(annotations.motion_class[idx_arr] == MOTION_DYNAMIC))
                if not has_real_dyn:
                    slot.promoted_no_dyn_streak += 1
                else:
                    slot.promoted_no_dyn_streak = 0
                if slot.is_promoted_crossing and (
                    (slot.promoted_no_dyn_streak >= 8 and world_spd < 0.55)
                    or (slot.age >= 10 and slot.max_world_disp_m < 0.85)
                ):
                    slot.active = False
                    continue

                # Confirmed Stationary-Clutter Pruner (D75): kill roadside trees/foliage that got confirmed
                # or falsely promoted during acceleration and then sit motionless (world_spd < 0.65 m/s).
                if slot.state == TRACK_STATE_CONFIRMED:
                    if world_spd < 0.65:
                        slot.stationary_streak += 1
                    else:
                        slot.stationary_streak = max(0, slot.stationary_streak - 3)
                    req_streak = 45 if slot.is_promoted_crossing else 35
                    if slot.stationary_streak >= req_streak:
                        in_outer_clutter = (abs(float(slot.x_fused[0])) >= 1.8) and (slot.excess_snr_ema < 4.0)
                        on_bnd = False
                        if road_corridor is not None:
                            b_ix = int(np.clip(math.floor((meas_x + 30.0) / 0.5), 0, 119))
                            b_iy = int(np.clip(math.floor(meas_y / 0.5), 0, 159))
                            on_bnd = int(road_corridor.zone_grid[b_iy, b_ix]) != ZONE_DRIVABLE_ROAD
                        # Clean D* -> S* handoff: any truly stopped vehicle (world_spd < 0.35 for >=45 frames)
                        # hands off cleanly to DOGMa static tracking so D* and S* never stack at traffic lights.
                        full_stop_handoff = (not slot.is_promoted_crossing) and (world_spd < 0.35) and (slot.stationary_streak >= 45)
                        if on_bnd or in_outer_clutter or full_stop_handoff:
                            slot.active = False
                            continue

                # Point ownership writeback
                for p_i in pts_global:
                    annotations.assigned_track_id[p_i] = slot.tid
                    annotations.clutter_hint[p_i] = CLUTTER_OBJECT
            else:
                # Missed frame -> coast & decay existence
                slot.misses += 1
                slot.last_num_pts = 0
                slot.last_point_indices = ()
                decay = 0.36 if slot.state in (TRACK_STATE_CONFIRMED, TRACK_STATE_COASTED) else 0.95
                slot.log_odds_exist = max(-5.0, slot.log_odds_exist - decay)
                p_exist = _sigmoid(slot.log_odds_exist)

                if slot.state == TRACK_STATE_TENTATIVE:
                    # Far-field 1-2 pt targets (R >= 22 m) occasionally miss 2 frames during birth
                    tent_max_miss = 3 if float(slot.x_fused[1]) >= 22.0 else 2
                    if slot.misses > tent_max_miss or p_exist < 0.18 or (slot.age >= 10 and slot.max_world_disp_m < 0.45):
                        slot.active = False
                else:
                    slot.state = TRACK_STATE_COASTED
                    for j_m in range(2):
                        slot.x_models[j_m][2] *= 0.80
                        slot.x_models[j_m][4] *= 0.50
                        slot.x_models[j_m][5] *= 0.70
                    self._fuse_imm(slot)
                    c_spd = math.hypot(float(slot.x_fused[2]), float(slot.x_fused[3]))
                    if c_spd < 0.65:
                        slot.stationary_streak += 1
                        req_streak = 45 if slot.is_promoted_crossing else 35
                        if slot.stationary_streak >= req_streak and abs(float(slot.x_fused[0])) >= 1.8 and slot.excess_snr_ema < 4.0:
                            slot.active = False
                            continue
                    else:
                        slot.stationary_streak = max(0, slot.stationary_streak - 3)
                    out_of_fov = (
                        float(slot.x_fused[1]) < 0.5
                        or float(slot.x_fused[1]) > 105.0
                        or abs(float(slot.x_fused[0])) > 55.0
                    )
                    max_coast = 5 if (float(slot.x_fused[1]) < 24.0 and abs(float(slot.x_fused[2])) > 1.8) else 12
                    if slot.misses > max_coast or p_exist < 0.14 or out_of_fov:
                        slot.active = False

        # 4. Merge redundant overlapping dynamic tracks (keeps older / higher-existence ID)
        for i in range(MAX_DYNAMIC_TRACKS):
            si = self._slots[i]
            if not si.active:
                continue
            for j in range(i + 1, MAX_DYNAMIC_TRACKS):
                sj = self._slots[j]
                if not sj.active:
                    continue
                d_pos = math.hypot(float(si.x_fused[0] - sj.x_fused[0]), float(si.x_fused[1] - sj.x_fused[1]))
                d_vel = math.hypot(float(si.x_fused[2] - sj.x_fused[2]), float(si.x_fused[3] - sj.x_fused[3]))
                if d_pos < 2.2 and d_vel < 2.2:
                    # Keep the more mature slot
                    if (si.state == TRACK_STATE_CONFIRMED, si.hits, si.log_odds_exist) >= (
                        sj.state == TRACK_STATE_CONFIRMED,
                        sj.hits,
                        sj.log_odds_exist,
                    ):
                        sj.active = False
                    else:
                        si.active = False
                        break

        # 5. Unallocated dynamic points -> 2D Polar DBSCAN -> Tentative Track Birth
        unclaimed_local = np.flatnonzero(~pt_claimed)
        if unclaimed_local.size > 0:
            uncl_global = dyn_indices[unclaimed_local]
            clusters = polar_dbscan_2d(
                range_m=annotations.range_m[uncl_global],
                azimuth_rad=annotations.azimuth_rad[uncl_global],
                world_vr_mps=annotations.world_vr_mps[uncl_global],
                excess_snr_db=annotations.excess_snr_db[uncl_global],
            )
            for cl in clusters:
                g_idx = uncl_global[np.asarray(cl, dtype=np.int32)]
                cx = float(np.mean(xr[g_idx]))
                cy = float(np.mean(yr[g_idx]))
                if cy < 1.5 or cy > 95.0 or abs(cx) > 16.0:
                    continue
                # Suppress weak off-road dynamic noise births outside road corridor
                ex_snr_m = float(np.mean(annotations.excess_snr_db[g_idx]))
                if abs(cx) > 9.0 and (g_idx.size < 2 or ex_snr_m < 0.0):
                    continue
                # Plan #132B: Zone-aware birth gate (block births behind solid walls/buildings)
                if road_corridor is not None:
                    b_ix = int(math.floor((cx - (-30.0)) / 0.5))
                    b_iy = int(math.floor((cy - 0.0) / 0.5))
                    if 0 <= b_iy < road_corridor.zone_grid.shape[0] and 0 <= b_ix < road_corridor.zone_grid.shape[1]:
                        z_here = int(road_corridor.zone_grid[b_iy, b_ix])
                        if z_here == ZONE_BEYOND_STRUCTURE:
                            continue
                        if z_here == ZONE_ROAD_BOUNDARY and g_idx.size < 2 and ex_snr_m < 1.5:
                            continue

                # Trust DOGMa & SceneAnalyzer in Static vs. Dynamic Ambiguity!
                # If a cluster lands on a confirmed WALL/BUILDING/FOLIAGE/POLE (ov==2) or S*/HARD_GUARD (ov==1),
                # block D* birth unless radar Doppler shows strong, multi-point physical breakout speed.
                ov_birth = self._classify_static_overlap(
                    cx, cy, road_corridor, static_tracks, occ_log_odds, occ_hits, occ_cell_class
                )
                mean_world_vr = float(np.mean(annotations.world_vr_mps[g_idx]))
                if ov_birth == 2 and not (g_idx.size >= 2 and abs(mean_world_vr) >= 3.2 and ex_snr_m >= 1.5):
                    continue
                if ov_birth == 1 and not (g_idx.size >= 2 and abs(mean_world_vr) >= 2.4):
                    continue

                # Proximity suppression against existing active tracks
                too_close = False
                for s in self._slots:
                    if s.active and math.hypot(cx - float(s.x_fused[0]), cy - float(s.x_fused[1])) < 2.2:
                        too_close = True
                        break
                if too_close:
                    continue

                az_c = math.atan2(cx, max(cy, 1e-3))
                # Initialize road-aligned WORLD velocity (never aim radial relative velocity at (0,0)!)
                vx_w0 = 0.0
                vy_w0 = float(np.clip(mean_world_vr / max(math.cos(az_c), 0.55), -30.0, 35.0))
                span_x = float(np.max(xr[g_idx]) - np.min(xr[g_idx])) + 0.8 if g_idx.size > 1 else 1.2
                span_y = float(np.max(yr[g_idx]) - np.min(yr[g_idx])) + 0.8 if g_idx.size > 1 else 1.4

                new_slot = self._spawn_track(
                    px=cx,
                    py=cy,
                    vx=vx_w0,
                    vy=vy_w0,
                    major=max(span_x, span_y),
                    minor=min(span_x, span_y),
                    excess_snr=ex_snr_m,
                    pt_indices=g_idx.tolist(),
                    from_promotion=False,
                    vr_birth=float(np.mean(vr[g_idx])),
                )
                if new_slot is not None:
                    for p_i in g_idx.tolist():
                        annotations.assigned_track_id[p_i] = new_slot.tid
                        annotations.clutter_hint[p_i] = CLUTTER_OBJECT

        # 6. Ingest Static-to-Dynamic Cross-Cell Promotions (zero-Doppler crossing targets!)
        for px, py, vx_e, vy_e in static_promotions:
            too_close = any(
                s.active and math.hypot(px - float(s.x_fused[0]), py - float(s.x_fused[1])) < 2.0
                for s in self._slots
            )
            if not too_close:
                self._spawn_track(
                    px=px,
                    py=py,
                    vx=vx_e,
                    vy=vy_e,
                    major=1.2,
                    minor=0.9,
                    excess_snr=0.0,
                    pt_indices=(),
                    from_promotion=True,
                )

        # 6B. DOGMa / SceneAnalyzer Static Dominance Pruner:
        # Even if D* started BEFORE S* / SceneAnalyzer matured, once DOGMa confirms a static
        # WALL/BUILDING/FOLIAGE/POLE or S*/HARD_GUARD at that footprint, prune any ambiguous D* track!
        for s in self._slots:
            if not s.active:
                continue
            sx_d, sy_d = float(s.x_fused[0]), float(s.x_fused[1])
            w_spd = math.hypot(float(s.x_fused[2]), float(s.x_fused[3]))
            ov = self._classify_static_overlap(
                sx_d, sy_d, road_corridor, static_tracks, occ_log_odds, occ_hits, occ_cell_class
            )
            if ov == 2:
                if (
                    w_spd < 2.2
                    or (s.hits <= 6 and w_spd < 5.5)
                    or s.is_promoted_crossing
                    or (s.age >= 6 and s.max_world_disp_m < 1.5)
                ):
                    s.active = False
            elif ov == 1:
                if s.is_promoted_crossing:
                    # Promoted zero-Doppler VRUs cross over road cells; only prune if stalled
                    if w_spd < 0.50 and s.hits >= 6:
                        s.active = False
                elif (
                    w_spd < 1.65
                    or (s.hits <= 4 and w_spd < 2.2)
                    or (s.age >= 6 and s.max_world_disp_m < 1.25)
                ):
                    s.active = False

        # 7. Emit TrackOutput snapshots (convert world velocity -> sensor-relative velocity for API parity)
        outputs: List[TrackOutput] = []
        for s in self._slots:
            if not s.active:
                continue
            # Suppress blind-coasting ghosts on lateral-crossing / immature tracks (FCW protection),
            # while allowing mature road-aligned tracks to coast through brief multi-frame dropouts.
            if s.state == TRACK_STATE_COASTED:
                is_lat_or_young = (float(s.x_fused[1]) < 24.0 and abs(float(s.x_fused[2])) > 1.8) or (s.hits < 7)
                max_emit_miss = 1 if (float(s.x_fused[1]) < 24.0 and abs(float(s.x_fused[2])) > 1.8) else (2 if is_lat_or_young else 8)
                if s.misses > max_emit_miss:
                    continue
            p_exist = _sigmoid(s.log_odds_exist)
            cls_hint = "VEHICLE" if (s.major_size >= 2.2 or s.excess_snr_ema >= 1.5) else "VRU"
            outputs.append(
                TrackOutput(
                    tid=s.tid,
                    x=float(s.x_fused[0]),
                    y=float(s.x_fused[1]),
                    vx=float(s.x_fused[2]) - ego.vx_right_mps,
                    vy=float(s.x_fused[3]) - ego.vy_fwd_mps,
                    ax=float(s.x_fused[4]),
                    ay=float(s.x_fused[5]),
                    major_size=s.major_size,
                    minor_size=s.minor_size,
                    orientation_deg=s.orientation_deg,
                    state=s.state,
                    is_stationary=False,
                    existence_prob=p_exist,
                    confidence_pct=int(round(p_exist * 100.0)),
                    num_points=s.last_num_pts,
                    excess_snr_mean=s.excess_snr_ema,
                    class_hint=cls_hint,
                    age_frames=s.age,
                    hits=s.hits,
                    misses=s.misses,
                    point_indices=s.last_point_indices,
                )
            )
        return outputs
