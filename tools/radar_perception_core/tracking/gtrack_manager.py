"""
========================================================================================
Stage 2B: GTRACK Point-to-Track Manager & Lifecycle (`tracking/gtrack_manager.py`)
========================================================================================

WHAT THIS FILE DOES:
  Manages the fixed 64-slot Dynamic Target Tracker (`D1..9999`), handling track
  prediction, direct point-to-track allocation, IMM-EKF updates, sidelobe/BPM ghost
  rejection, Bayesian existence & displacement confirmation, coasting, merging, and birth.

HOW IT WORKS:
  1. Predicts all active slots with ego compensation (`tracking/imm_ekf.py`).
  2. `_allocate_points`: Claims raw dynamic points directly via 3-DOF polar Mahalanobis
     gating BEFORE clustering (confirmed tracks get priority), plus zero-Doppler VRU
     association fallback for promoted crossing pedestrians.
  3. Updates claimed tracks with linear-SNR weighted polar centroids, clamps single-hit
     lateral velocity spikes, and runs `_check_doppler_consistency` (rejects unwindowed
     8-antenna angle-FFT wall sidelobe ghosts via `dR/dt` vs. Doppler mismatch).
  4. Enforces Bayesian log-odds existence + physical world-displacement confirmation
     (kills +-15.18 m/s BPM-aliased walls and standstill jitter).
  5. Merges duplicate tracks, clusters unclaimed points via `polar_dbscan_2d`, ingests
     `S* -> D*` VRU promotions, and prunes static overlaps (`static_arbitration.py`).

HOW THIS DIFFERS FROM / EXCELS OVER THE OLD ONBOARD TI TLV3 TRACKER:
  - Old TI TLV3 tracker: ran DBSCAN *before* track association (so a far car dipping
    from 3 pts to 1 pt dropped/re-spawned constantly) and had no physical displacement
    guard or `dR/dt` vs. Doppler sidelobe check.
  - Custom tracker: direct point-to-track polar Mahalanobis allocation retains 1-point
    far targets seamlessly for 15+ frames with zero churn, while rejecting BPM/FFT ghosts.

C++ MIRROR: `app/src/main/cpp/radar_perception_core/src/tracking/gtrack_manager.cpp`
TUNING:     `tuning.py -> GtrackTuning`, `ImmEkfTuning`, `PolarDbscanTuning`
========================================================================================
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

import numpy as np

from ..data_models import (
    CLUTTER_NOISE,
    CLUTTER_OBJECT,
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
from ..profile import RadarSensorProfile
from ..tuning import DEFAULT_TUNING, GtrackTuning, ImmEkfTuning, PolarDbscanTuning
from .imm_ekf import (
    imm_fuse,
    imm_predict,
    imm_update_polar,
    polar_measurement_model,
    sigmoid,
)
from .polar_dbscan import polar_dbscan_2d
from .static_arbitration import (
    allow_dynamic_birth_on_static,
    classify_static_overlap,
    should_prune_by_static_dominance,
)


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

    # Promoted crossing VRU / stationary pruner state
    is_promoted_crossing: bool = False
    stationary_streak: int = 0
    promoted_no_dyn_streak: int = 0


class GtrackDynamicTracker:
    """Zero-SciPy GTRACK-style dynamic extended-object multi-target tracker."""

    def __init__(
        self,
        profile: RadarSensorProfile,
        tuning: Optional[GtrackTuning] = None,
        imm_tuning: Optional[ImmEkfTuning] = None,
        dbscan_tuning: Optional[PolarDbscanTuning] = None,
    ) -> None:
        self.profile = profile
        self.tuning = tuning or DEFAULT_TUNING.gtrack
        self.imm_tuning = imm_tuning or DEFAULT_TUNING.imm
        self.dbscan_tuning = dbscan_tuning or DEFAULT_TUNING.dbscan
        self._slots: List[_DynamicSlot] = [_DynamicSlot() for _ in range(self.tuning.max_dynamic_tracks)]
        self._next_tid: int = DYNAMIC_TID_START
        p_cv = self.imm_tuning.pi_cv_to_cv
        p_ca = self.imm_tuning.pi_ca_to_ca
        self._PI = np.array([[p_cv, 1.0 - p_cv], [1.0 - p_ca, p_ca]], dtype=np.float64)

    def reset(self) -> None:
        for s in self._slots:
            s.active = False
        self._next_tid = DYNAMIC_TID_START

    def _predict_slot(self, slot: _DynamicSlot, dt: float, ego: EgoState) -> None:
        slot.x_models, slot.P_models, slot.mu = imm_predict(
            slot.x_models, slot.P_models, slot.mu, dt, ego, self._PI, self.imm_tuning
        )
        slot.x_fused, slot.P_fused = imm_fuse(slot.x_models, slot.P_models, slot.mu)
        if not ego.is_standstill:
            c = math.cos(ego.delta_yaw_rad)
            s = math.sin(ego.delta_yaw_rad)
            rx = slot.birth_x_warped - ego.delta_x_m
            ry = slot.birth_y_warped - ego.delta_y_m
            slot.birth_x_warped = rx * c + ry * s
            slot.birth_y_warped = -rx * s + ry * c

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
        P0 = np.diag(self.imm_tuning.init_p0_diag).astype(np.float64)

        free_slot.active = True
        free_slot.tid = tid
        free_slot.state = TRACK_STATE_TENTATIVE
        free_slot.x_fused = x0.copy()
        free_slot.P_fused = P0.copy()
        free_slot.x_models = [x0.copy(), x0.copy()]
        free_slot.P_models = [P0.copy(), P0.copy()]
        free_slot.mu = np.array(self.imm_tuning.init_mu_spawn, dtype=np.float64)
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

    def _check_doppler_consistency(
        self,
        slot: _DynamicSlot,
        r_c: float,
        th_c: float,
        vr_c: float,
        dt: float,
        v_sens_x: float,
        v_sens_y: float,
    ) -> Tuple[bool, bool, float]:
        """Returns `(is_sidelobe_viol, sidelobe_suspect, rate_err)`."""
        t = self.tuning
        if slot.prev_meas_r > 0.0 and 1 <= slot.steps_since_hit <= t.dop_cons_max_gap_steps:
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
        if slot.dop_cons_dur_s >= t.dop_cons_min_dur_s and slot.hits >= t.dop_cons_min_hits:
            v_geom = slot.cum_dr_meas / slot.dop_cons_dur_s
            v_dop = slot.cum_dr_dop / slot.dop_cons_dur_s
            rate_err = abs(v_geom - v_dop)
            abs_az_deg = abs(math.degrees(th_c))
            ego_spd_xy = math.hypot(v_sens_x, v_sens_y)
            if (
                slot.dop_cons_dur_s >= t.dop_kill_min_dur_s
                and slot.hits >= t.dop_kill_min_hits
                and abs(v_dop) > t.dop_kill_min_abs_vdop_mps
            ):
                if rate_err > max(t.dop_kill_abs_err_mps, t.dop_kill_rel_err * abs(v_dop)):
                    is_sidelobe_viol = True
            if (
                not is_sidelobe_viol
                and abs_az_deg >= t.sidelobe_min_abs_az_deg
                and ego_spd_xy >= t.sidelobe_min_ego_spd_mps
                and v_dop < t.sidelobe_max_vdop_mps
            ):
                sin_m = math.sin(th_c)
                sgn_a = 1.0 if th_c >= 0.0 else -1.0
                sidelobe_wall_match = False
                for d_sin in t.sidelobe_d_sins:
                    sin_w = sin_m + sgn_a * d_sin
                    if abs(sin_w) <= 0.995:
                        th_w = math.asin(sin_w)
                        vr_w = -(v_sens_x * math.sin(th_w) + v_sens_y * math.cos(th_w))
                        if abs(vr_c - vr_w) <= max(t.sidelobe_vr_tol_min_mps, t.sidelobe_vr_tol_rel * abs(vr_w)):
                            sidelobe_wall_match = True
                            break
                if sidelobe_wall_match and (
                    rate_err >= t.sidelobe_rate_err_mps or abs(v_geom) <= t.sidelobe_geom_ratio * abs(v_dop)
                ):
                    sidelobe_suspect = True
                    if slot.hits >= t.sidelobe_kill_min_hits and slot.dop_cons_dur_s >= t.sidelobe_kill_min_dur_s:
                        is_sidelobe_viol = True
        return is_sidelobe_viol, sidelobe_suspect, rate_err

    def _allocate_points(
        self,
        active_slots: List[_DynamicSlot],
        dyn_indices: np.ndarray,
        xr: np.ndarray,
        yr: np.ndarray,
        vr: np.ndarray,
        annotations: PointAnnotations,
        ego: EgoState,
        v_sens_x: float,
        v_sens_y: float,
    ) -> Tuple[List[List[int]], np.ndarray]:
        t = self.tuning
        n_dyn = dyn_indices.size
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
                h_pred, H = polar_measurement_model(slot.x_fused, v_sens_x, v_sens_y)
                pr, pth, pvr = float(h_pred[0]), float(h_pred[1]), float(h_pred[2])
                if pr < t.alloc_min_range_m or pr > t.alloc_max_range_m:
                    continue

                var_r, var_th, var_vr = self.profile.polar_measurement_variances(pr, pth, slot.excess_snr_ema)
                ext_r = 0.5 * slot.major_size
                ext_th = math.atan2(0.5 * max(slot.minor_size, 1.2), max(pr, 2.0))
                R_gate = np.diag([var_r + ext_r * ext_r, var_th + ext_th * ext_th, var_vr + t.alloc_vr_var_pad])
                S = H @ slot.P_fused @ H.T + R_gate + 1e-5 * np.eye(3)
                try:
                    S_inv = np.linalg.inv(S)
                except np.linalg.LinAlgError:
                    continue

                chi2_lim = t.chi2_lim_confirmed if is_conf else t.chi2_lim_tentative
                max_dr = t.max_dr_confirmed_m if is_conf else t.max_dr_tentative_m
                max_dth = max(
                    math.radians(t.max_dth_min_deg),
                    math.atan2(t.max_dth_lat_confirmed_m if is_conf else t.max_dth_lat_tentative_m, max(pr, 2.0)),
                )
                max_dvr = t.max_dvr_confirmed_mps if is_conf else t.max_dvr_tentative_mps

                dr = d_r - pr
                dth = (d_th - pth + math.pi) % (2.0 * math.pi) - math.pi
                dvr = d_vr - pvr

                hard_ok = (np.abs(dr) <= max_dr) & (np.abs(dth) <= max_dth) & (np.abs(dvr) <= max_dvr)
                cand_k = np.flatnonzero(hard_ok)
                if cand_k.size == 0:
                    continue

                innovs = np.column_stack([dr[cand_k], dth[cand_k], dvr[cand_k]])
                d2 = np.einsum("ki,ij,kj->k", innovs, S_inv, innovs)
                priority_bias = 0.0 if is_conf else t.tentative_priority_bias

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

        # Zero-Doppler crossing VRU fallback (strictly slow ego & ZONE_DRIVABLE_ROAD)
        ego_spd_now = math.hypot(ego.vx_right_mps, ego.vy_fwd_mps)
        promoted_needing_pts = [
            (s_i, slot)
            for s_i, slot in enumerate(active_slots)
            if slot.is_promoted_crossing and not slot_alloc[s_i]
        ]
        if promoted_needing_pts and ego_spd_now <= t.zd_max_ego_spd_mps:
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
                r2_zd = t.zd_assoc_radius_m * t.zd_assoc_radius_m
                for s_i, slot in promoted_needing_pts:
                    px_s, py_s = float(slot.x_fused[0]), float(slot.x_fused[1])
                    if abs(px_s) > t.zd_max_abs_x_m or py_s < t.zd_min_y_m or py_s > t.zd_max_y_m:
                        continue
                    dist2 = (zx - px_s) ** 2 + (zy - py_s) ** 2
                    near_k = np.flatnonzero(dist2 <= r2_zd)
                    if near_k.size > 0:
                        slot_alloc[s_i].extend(zd_indices[near_k].tolist())
        return slot_alloc, pt_claimed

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
        t = self.tuning
        im = self.imm_tuning
        dt = float(np.clip(dt_s, 0.005, 0.25))

        # 1. Predict all active tracks with exact ego compensation
        active_slots: List[_DynamicSlot] = []
        for s in self._slots:
            if s.active:
                self._predict_slot(s, dt, ego)
                active_slots.append(s)
        active_slots.sort(
            key=lambda s: (1 if s.state in (TRACK_STATE_CONFIRMED, TRACK_STATE_COASTED) else 0, s.age, s.hits),
            reverse=True,
        )

        v_sens_x = ego.vx_right_mps - ego.yaw_rate_radps * self.profile.mount_y_fwd_m
        v_sens_y = ego.vy_fwd_mps + ego.yaw_rate_radps * self.profile.mount_x_right_m

        # 2. Eligible dynamic points & polar Mahalanobis allocation
        dyn_mask = (
            (annotations.motion_class == MOTION_DYNAMIC)
            & (annotations.multipath_flag == MULTIPATH_NONE)
            & (annotations.clutter_hint != CLUTTER_NOISE)
        )
        dyn_indices = np.flatnonzero(dyn_mask)
        slot_alloc, pt_claimed = self._allocate_points(
            active_slots, dyn_indices, xr, yr, vr, annotations, ego, v_sens_x, v_sens_y
        )

        # 3. Update allocated tracks & coast missed tracks
        for s_i, slot in enumerate(active_slots):
            pts_global = slot_alloc[s_i]
            slot.age += 1
            slot.steps_since_hit += 1
            if pts_global:
                idx_arr = np.asarray(pts_global, dtype=np.int32)
                n_p = idx_arr.size

                s_lin = np.power(10.0, np.clip(snr_db[idx_arr].astype(np.float64), 0.0, 45.0) / 10.0)
                w = s_lin / max(float(np.sum(s_lin)), 1e-9)
                r_c = float(np.sum(w * annotations.range_m[idx_arr]))
                th_pts = annotations.azimuth_rad[idx_arr].astype(np.float64)
                th_c = math.atan2(float(np.sum(w * np.sin(th_pts))), float(np.sum(w * np.cos(th_pts))))
                vr_c = float(np.sum(w * vr[idx_arr]))
                ex_snr_c = float(np.mean(annotations.excess_snr_db[idx_arr]))

                var_r, var_th, var_vr = self.profile.polar_measurement_variances(r_c, th_c, ex_snr_c)
                inv_sqrt_n = 1.0 / math.sqrt(float(n_p))
                disp_r = float(np.var(annotations.range_m[idx_arr])) if n_p >= 2 else 0.0
                disp_th = float(np.var(th_pts)) if n_p >= 2 else 0.0
                disp_vr = float(np.var(vr[idx_arr])) if n_p >= 2 else 0.0
                dw = t.disp_var_weight
                R_eff = np.diag([
                    var_r * inv_sqrt_n + dw * disp_r,
                    var_th * inv_sqrt_n + dw * disp_th,
                    var_vr * inv_sqrt_n + dw * disp_vr,
                ])

                vx_before = float(slot.x_fused[2])
                slot.x_models, slot.P_models, slot.mu, nis = imm_update_polar(
                    slot.x_models, slot.P_models, slot.mu,
                    np.array([r_c, th_c, vr_c], dtype=np.float64),
                    R_eff, v_sens_x=v_sens_x, v_sens_y=v_sens_y, tuning=im,
                )
                slot.x_fused, slot.P_fused = imm_fuse(slot.x_models, slot.P_models, slot.mu)

                dvx = float(slot.x_fused[2]) - vx_before
                max_dvx = im.max_dvx_early_or_1pt if (slot.hits <= im.early_hits_thresh or n_p == 1) else im.max_dvx_mature
                if abs(dvx) > max_dvx:
                    vx_cap = vx_before + math.copysign(max_dvx, dvx)
                    for j_m in range(2):
                        slot.x_models[j_m][2] = vx_cap
                        slot.x_models[j_m][4] = float(np.clip(slot.x_models[j_m][4], -im.clamped_ax_lim, im.clamped_ax_lim))
                    slot.x_fused, slot.P_fused = imm_fuse(slot.x_models, slot.P_models, slot.mu)

                slot.hits += 1
                slot.misses = 0
                slot.last_num_pts = n_p
                slot.last_point_indices = tuple(pts_global)
                slot.excess_snr_ema = t.snr_ema_alpha * ex_snr_c + (1.0 - t.snr_ema_alpha) * slot.excess_snr_ema

                is_viol, sidelobe_suspect, rate_err = self._check_doppler_consistency(
                    slot, r_c, th_c, vr_c, dt, v_sens_x, v_sens_y
                )
                if is_viol:
                    slot.active = False
                    continue

                snr_bonus = float(np.clip(t.exist_snr_gain * ex_snr_c, t.exist_snr_min, t.exist_snr_max))
                nis_bonus = t.exist_nis_good_bonus if nis < t.exist_nis_thresh else t.exist_nis_poor_bonus
                slot.log_odds_exist = min(t.exist_lo_max, slot.log_odds_exist + t.exist_hit_base + nis_bonus + snr_bonus)

                meas_x = r_c * math.sin(th_c)
                meas_y = r_c * math.cos(th_c)
                disp_w = math.hypot(meas_x - slot.birth_x_warped, meas_y - slot.birth_y_warped)
                if disp_w > slot.max_world_disp_m:
                    slot.max_world_disp_m = disp_w

                vx_w, vy_w = float(slot.x_fused[2]), float(slot.x_fused[3])
                world_spd = math.hypot(vx_w, vy_w)
                if world_spd > t.extent_ori_min_spd_mps:
                    slot.orientation_deg = math.degrees(math.atan2(vx_w, vy_w))
                if n_p >= 2:
                    px_g = xr[idx_arr].astype(np.float64)
                    py_g = yr[idx_arr].astype(np.float64)
                    hdg = math.radians(slot.orientation_deg)
                    ux_h, uy_h = math.sin(hdg), math.cos(hdg)
                    along = (px_g - float(slot.x_fused[0])) * ux_h + (py_g - float(slot.x_fused[1])) * uy_h
                    across = (px_g - float(slot.x_fused[0])) * uy_h - (py_g - float(slot.x_fused[1])) * ux_h
                    meas_maj = float(np.clip(np.max(along) - np.min(along) + 0.8, 1.0, 12.0))
                    meas_min = float(np.clip(np.max(across) - np.min(across) + 0.6, 0.8, 4.0))
                    ea = t.extent_ema_alpha
                    slot.major_size = ea * meas_maj + (1.0 - ea) * slot.major_size
                    slot.minor_size = ea * meas_min + (1.0 - ea) * slot.minor_size

                p_exist = sigmoid(slot.log_odds_exist)
                if slot.state == TRACK_STATE_TENTATIVE:
                    elapsed_s = max(slot.age * dt, 0.15)
                    disp_rate = slot.max_world_disp_m / elapsed_s
                    dop_consistent = (disp_rate >= t.conf_disp_rate_ratio * min(world_spd, 16.0)) or (
                        slot.max_world_disp_m >= t.conf_disp_override_m
                    )
                    on_boundary = False
                    if road_corridor is not None:
                        b_ix = int(math.floor((meas_x - (-30.0)) / 0.5))
                        b_iy = int(math.floor((meas_y - 0.0) / 0.5))
                        if 0 <= b_iy < road_corridor.zone_grid.shape[0] and 0 <= b_ix < road_corridor.zone_grid.shape[1]:
                            on_boundary = int(road_corridor.zone_grid[b_iy, b_ix]) == ZONE_ROAD_BOUNDARY
                    min_hits_conf = (
                        t.conf_min_hits_boundary
                        if on_boundary
                        else (t.conf_min_hits_suspect if (sidelobe_suspect or rate_err > t.conf_rate_err_strict_mps) else t.conf_min_hits_normal)
                    )
                    disp_req = t.conf_disp_req_boundary_m if on_boundary else t.conf_disp_req_normal_m
                    hits_ok = (slot.hits >= min_hits_conf) or (
                        not sidelobe_suspect
                        and not on_boundary
                        and rate_err <= t.conf_rate_err_strict_mps
                        and slot.hits >= t.conf_fast_hits
                        and slot.max_world_disp_m >= t.conf_fast_disp_m
                    )
                    lat_ok = (abs(vx_w) <= t.conf_lat_vx_normal_mps) or (
                        slot.hits >= t.conf_lat_vx_high_hits
                        and abs(vx_w) <= t.conf_lat_vx_high_mps
                        and slot.dop_cons_dur_s >= t.conf_lat_vx_high_dur_s
                    )
                    if hits_ok and lat_ok and p_exist >= t.conf_min_p_exist and slot.max_world_disp_m >= disp_req and dop_consistent:
                        slot.state = TRACK_STATE_CONFIRMED
                elif slot.state == TRACK_STATE_COASTED:
                    slot.state = TRACK_STATE_CONFIRMED

                has_real_dyn = bool(np.any(annotations.motion_class[idx_arr] == MOTION_DYNAMIC))
                slot.promoted_no_dyn_streak = 0 if has_real_dyn else slot.promoted_no_dyn_streak + 1
                if slot.is_promoted_crossing and (
                    (slot.promoted_no_dyn_streak >= t.promo_no_dyn_kill_streak and world_spd < t.promo_no_dyn_max_spd_mps)
                    or (slot.age >= t.promo_stall_age and slot.max_world_disp_m < t.promo_stall_max_disp_m)
                ):
                    slot.active = False
                    continue

                if slot.state == TRACK_STATE_CONFIRMED:
                    if world_spd < t.stat_prune_spd_mps:
                        slot.stationary_streak += 1
                    else:
                        slot.stationary_streak = max(0, slot.stationary_streak - 3)
                    req_streak = t.stat_prune_streak_promo if slot.is_promoted_crossing else t.stat_prune_streak_normal
                    if slot.stationary_streak >= req_streak:
                        in_outer_clutter = (abs(float(slot.x_fused[0])) >= t.stat_prune_outer_abs_x_m) and (
                            slot.excess_snr_ema < t.stat_prune_outer_max_snr_db
                        )
                        on_bnd = False
                        if road_corridor is not None:
                            b_ix = int(np.clip(math.floor((meas_x + 30.0) / 0.5), 0, 119))
                            b_iy = int(np.clip(math.floor(meas_y / 0.5), 0, 159))
                            on_bnd = int(road_corridor.zone_grid[b_iy, b_ix]) != ZONE_DRIVABLE_ROAD
                        full_stop_handoff = (
                            (not slot.is_promoted_crossing)
                            and (world_spd < t.handoff_stop_spd_mps)
                            and (slot.stationary_streak >= t.handoff_stop_streak)
                        )
                        if on_bnd or in_outer_clutter or full_stop_handoff:
                            slot.active = False
                            continue

                for p_i in pts_global:
                    annotations.assigned_track_id[p_i] = slot.tid
                    annotations.clutter_hint[p_i] = CLUTTER_OBJECT
            else:
                slot.misses += 1
                slot.last_num_pts = 0
                slot.last_point_indices = ()
                decay = (
                    t.exist_miss_decay_confirmed
                    if slot.state in (TRACK_STATE_CONFIRMED, TRACK_STATE_COASTED)
                    else t.exist_miss_decay_tentative
                )
                slot.log_odds_exist = max(t.exist_lo_min, slot.log_odds_exist - decay)
                p_exist = sigmoid(slot.log_odds_exist)

                if slot.state == TRACK_STATE_TENTATIVE:
                    tent_max_miss = t.tent_max_miss_far if float(slot.x_fused[1]) >= t.tent_far_range_m else t.tent_max_miss_near
                    if (
                        slot.misses > tent_max_miss
                        or p_exist < t.tent_min_p_exist
                        or (slot.age >= t.tent_stall_age and slot.max_world_disp_m < t.tent_stall_max_disp_m)
                    ):
                        slot.active = False
                else:
                    slot.state = TRACK_STATE_COASTED
                    for j_m in range(2):
                        slot.x_models[j_m][2] *= t.coast_vx_decay
                        slot.x_models[j_m][4] *= t.coast_ax_decay
                        slot.x_models[j_m][5] *= t.coast_ay_decay
                    slot.x_fused, slot.P_fused = imm_fuse(slot.x_models, slot.P_models, slot.mu)
                    c_spd = math.hypot(float(slot.x_fused[2]), float(slot.x_fused[3]))
                    if c_spd < t.stat_prune_spd_mps:
                        slot.stationary_streak += 1
                        req_streak = t.stat_prune_streak_promo if slot.is_promoted_crossing else t.stat_prune_streak_normal
                        if (
                            slot.stationary_streak >= req_streak
                            and abs(float(slot.x_fused[0])) >= t.stat_prune_outer_abs_x_m
                            and slot.excess_snr_ema < t.stat_prune_outer_max_snr_db
                        ):
                            slot.active = False
                            continue
                    else:
                        slot.stationary_streak = max(0, slot.stationary_streak - 3)
                    out_of_fov = (
                        float(slot.x_fused[1]) < t.fov_min_y_m
                        or float(slot.x_fused[1]) > t.fov_max_y_m
                        or abs(float(slot.x_fused[0])) > t.fov_max_abs_x_m
                    )
                    is_lat_cross = (
                        float(slot.x_fused[1]) < t.coast_lat_cross_max_y_m
                        and abs(float(slot.x_fused[2])) > t.coast_lat_cross_min_vx_mps
                    )
                    max_coast = t.coast_max_miss_lat_cross if is_lat_cross else t.coast_max_miss_normal
                    if slot.misses > max_coast or p_exist < t.coast_min_p_exist or out_of_fov:
                        slot.active = False

        # 4. Merge redundant overlapping dynamic tracks
        n_slots = len(self._slots)
        for i in range(n_slots):
            si = self._slots[i]
            if not si.active:
                continue
            for j in range(i + 1, n_slots):
                sj = self._slots[j]
                if not sj.active:
                    continue
                d_pos = math.hypot(float(si.x_fused[0] - sj.x_fused[0]), float(si.x_fused[1] - sj.x_fused[1]))
                d_vel = math.hypot(float(si.x_fused[2] - sj.x_fused[2]), float(si.x_fused[3] - sj.x_fused[3]))
                if d_pos < t.merge_max_dpos_m and d_vel < t.merge_max_dvel_mps:
                    if (si.state == TRACK_STATE_CONFIRMED, si.hits, si.log_odds_exist) >= (
                        sj.state == TRACK_STATE_CONFIRMED,
                        sj.hits,
                        sj.log_odds_exist,
                    ):
                        sj.active = False
                    else:
                        si.active = False
                        break

        # 5. Unallocated dynamic points -> 2D Polar DBSCAN -> Tentative track birth
        unclaimed_local = np.flatnonzero(~pt_claimed)
        if unclaimed_local.size > 0:
            uncl_global = dyn_indices[unclaimed_local]
            clusters = polar_dbscan_2d(
                range_m=annotations.range_m[uncl_global],
                azimuth_rad=annotations.azimuth_rad[uncl_global],
                world_vr_mps=annotations.world_vr_mps[uncl_global],
                excess_snr_db=annotations.excess_snr_db[uncl_global],
                tuning=self.dbscan_tuning,
            )
            for cl in clusters:
                g_idx = uncl_global[np.asarray(cl, dtype=np.int32)]
                cx = float(np.mean(xr[g_idx]))
                cy = float(np.mean(yr[g_idx]))
                if cy < t.birth_min_y_m or cy > t.birth_max_y_m or abs(cx) > t.birth_max_abs_x_m:
                    continue
                ex_snr_m = float(np.mean(annotations.excess_snr_db[g_idx]))
                if abs(cx) > t.birth_outer_abs_x_m and (g_idx.size < 2 or ex_snr_m < 0.0):
                    continue
                if road_corridor is not None:
                    b_ix = int(math.floor((cx - (-30.0)) / 0.5))
                    b_iy = int(math.floor((cy - 0.0) / 0.5))
                    if 0 <= b_iy < road_corridor.zone_grid.shape[0] and 0 <= b_ix < road_corridor.zone_grid.shape[1]:
                        z_here = int(road_corridor.zone_grid[b_iy, b_ix])
                        if z_here == ZONE_BEYOND_STRUCTURE:
                            continue
                        if z_here == ZONE_ROAD_BOUNDARY and g_idx.size < 2 and ex_snr_m < t.birth_bnd_min_snr_db:
                            continue

                ov_birth = classify_static_overlap(
                    cx, cy, road_corridor, static_tracks, occ_log_odds, occ_hits, occ_cell_class, tuning=t
                )
                mean_world_vr = float(np.mean(annotations.world_vr_mps[g_idx]))
                if not allow_dynamic_birth_on_static(ov_birth, g_idx.size, mean_world_vr, ex_snr_m, tuning=t):
                    continue

                if any(
                    s.active and math.hypot(cx - float(s.x_fused[0]), cy - float(s.x_fused[1])) < t.birth_prox_supp_m
                    for s in self._slots
                ):
                    continue

                az_c = math.atan2(cx, max(cy, 1e-3))
                vx_w0 = 0.0
                vy_w0 = float(np.clip(mean_world_vr / max(math.cos(az_c), 0.55), -30.0, 35.0))
                span_x = float(np.max(xr[g_idx]) - np.min(xr[g_idx])) + 0.8 if g_idx.size > 1 else 1.2
                span_y = float(np.max(yr[g_idx]) - np.min(yr[g_idx])) + 0.8 if g_idx.size > 1 else 1.4

                new_slot = self._spawn_track(
                    px=cx, py=cy, vx=vx_w0, vy=vy_w0,
                    major=max(span_x, span_y), minor=min(span_x, span_y),
                    excess_snr=ex_snr_m, pt_indices=g_idx.tolist(),
                    from_promotion=False, vr_birth=float(np.mean(vr[g_idx])),
                )
                if new_slot is not None:
                    for p_i in g_idx.tolist():
                        annotations.assigned_track_id[p_i] = new_slot.tid
                        annotations.clutter_hint[p_i] = CLUTTER_OBJECT

        # 6. Ingest Static-to-Dynamic Cross-Cell Promotions
        for px, py, vx_e, vy_e in static_promotions:
            too_close = any(
                s.active and math.hypot(px - float(s.x_fused[0]), py - float(s.x_fused[1])) < t.promo_prox_supp_m
                for s in self._slots
            )
            if not too_close:
                self._spawn_track(
                    px=px, py=py, vx=vx_e, vy=vy_e,
                    major=1.2, minor=0.9, excess_snr=0.0,
                    pt_indices=(), from_promotion=True,
                )

        # 6B. DOGMa / SceneAnalyzer Static Dominance Pruner
        for s in self._slots:
            if not s.active:
                continue
            ov = classify_static_overlap(
                float(s.x_fused[0]), float(s.x_fused[1]),
                road_corridor, static_tracks, occ_log_odds, occ_hits, occ_cell_class, tuning=t,
            )
            w_spd = math.hypot(float(s.x_fused[2]), float(s.x_fused[3]))
            if should_prune_by_static_dominance(
                ov, w_spd, s.hits, s.age, s.max_world_disp_m, s.is_promoted_crossing, tuning=t
            ):
                s.active = False

        # 7. Emit TrackOutput snapshots (world velocity -> sensor-relative velocity)
        outputs: List[TrackOutput] = []
        for s in self._slots:
            if not s.active:
                continue
            if s.state == TRACK_STATE_COASTED:
                is_lat_cross = (
                    float(s.x_fused[1]) < t.coast_lat_cross_max_y_m
                    and abs(float(s.x_fused[2])) > t.coast_lat_cross_min_vx_mps
                )
                is_lat_or_young = is_lat_cross or (s.hits < t.coast_young_hits_thresh)
                max_emit_miss = (
                    t.coast_emit_miss_lat_cross
                    if is_lat_cross
                    else (t.coast_emit_miss_young if is_lat_or_young else t.coast_emit_miss_mature)
                )
                if s.misses > max_emit_miss:
                    continue
            p_exist = sigmoid(s.log_odds_exist)
            cls_hint = (
                "VEHICLE"
                if (s.major_size >= t.vehicle_min_major_m or s.excess_snr_ema >= t.vehicle_min_excess_snr_db)
                else "VRU"
            )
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
