"""
Stage 0: Tiered Ego-Motion Estimator & Grade-Safe ZUPT Standstill Lock (Plan #132).

Tier Priority:
  1. VCU CAN (TLV 5) speed + calibrated gyro yaw rate (CAN IMU or Phone 200 Hz IMU fallback)
  2. Phone 200 Hz IMU yaw rate + Pure-Radar Doppler RANSAC forward speed
  3. Pure-Radar Doppler RANSAC (vx, vy) with straight-ahead yaw fallback

Grade-Safe ZUPT (Zero-Velocity Update):
  Uses CAN / RANSAC speed + gyro norm (never raw accelerometer magnitude, which fails on
  slopes/braking) with 3-frame hysteresis so stationary occupancy grids have ZERO drift
  when stopped at traffic lights or parked.
"""

from __future__ import annotations

import math
from typing import Optional, Tuple

import numpy as np

from .profile import RadarSensorProfile
from .data_models import EgoHint, EgoState


class EgoMotionEstimator:
    """Stateful, Kotlin-ready tiered ego-motion estimator with deterministic RANSAC & ZUPT."""

    def __init__(self, profile: RadarSensorProfile) -> None:
        self.profile = profile
        self._vx_filt: float = 0.0
        self._vy_filt: float = 0.0
        self._yaw_filt: float = 0.0
        self._phone_yaw_bias: float = 0.0
        self._is_standstill: bool = False
        self._stop_streak: int = 0
        self._move_streak: int = 0
        # Runtime watchdog for silent stuck CAN IMU (can_yaw == 0 while vehicle is moving/turning)
        self._can_yaw_zero_moving_streak: int = 0
        self._can_yaw_watchdog_stuck: bool = False
        # Runtime watchdog for frozen / stuck radar-reported CAN speed
        self._can_spd_prev: float = float("nan")
        self._can_spd_stuck_streak: int = 0
        self._can_spd_watchdog_stuck: bool = False

    def reset(self) -> None:
        self._vx_filt = 0.0
        self._vy_filt = 0.0
        self._yaw_filt = 0.0
        self._phone_yaw_bias = 0.0
        self._is_standstill = False
        self._stop_streak = 0
        self._move_streak = 0
        self._can_yaw_zero_moving_streak = 0
        self._can_yaw_watchdog_stuck = False
        self._can_spd_prev = float("nan")
        self._can_spd_stuck_streak = 0
        self._can_spd_watchdog_stuck = False

    @staticmethod
    def _doppler_ransac(
        xr: np.ndarray,
        yr: np.ndarray,
        vr: np.ndarray,
        inlier_thresh: float = 0.55,
    ) -> Tuple[float, float, float]:
        """
        Deterministic (no RNG dependency for Kotlin 1:1 parity) 2-point Doppler RANSAC
        estimating (vx_right, vy_fwd, inlier_ratio) from static environment points:
            v_r = -(vx * sin(theta) + vy * cos(theta))
        """
        n = xr.size
        if n < 4:
            return 0.0, 0.0, 0.0
        rr = np.hypot(xr, yr)
        ok = (rr >= 1.5) & (rr <= 80.0)
        if int(np.sum(ok)) < 4:
            return 0.0, 0.0, 0.0
        ux = xr[ok] / rr[ok]
        uy = yr[ok] / rr[ok]
        v = vr[ok]
        m = v.size

        # Hypothesis 0: pure forward motion (vx = 0) median seed
        fwd = uy > 0.35
        best_vy = float(np.median(-v[fwd] / uy[fwd])) if np.any(fwd) else 0.0
        best_vy = float(np.clip(best_vy, -15.0, 45.0))
        best_vx = 0.0
        best_inl = np.abs(v + best_vy * uy) < inlier_thresh
        best_cnt = int(np.sum(best_inl))

        # Hypothesis 1: standstill seed (vx = 0, vy = 0)
        zero_inl = np.abs(v) < inlier_thresh
        zero_cnt = int(np.sum(zero_inl))
        if zero_cnt > best_cnt:
            best_cnt = zero_cnt
            best_inl = zero_inl
            best_vx, best_vy = 0.0, 0.0

        # Deterministic strided 2-point pairs across angularly separated points
        stride = max(1, m // 16)
        cand_idx = list(range(0, m, stride))[:16]
        k = len(cand_idx)
        for a in range(k):
            i = cand_idx[a]
            for b in range(a + 1, k):
                j = cand_idx[b]
                det = ux[i] * uy[j] - ux[j] * uy[i]
                if abs(det) < 0.16:
                    continue
                cvx = (-v[i] * uy[j] + v[j] * uy[i]) / det
                cvy = (-ux[i] * v[j] + ux[j] * v[i]) / det
                if abs(cvx) > 4.0 or cvy < -15.0 or cvy > 45.0:
                    continue
                inl = np.abs(v + cvx * ux + cvy * uy) < inlier_thresh
                cnt = int(np.sum(inl))
                if cnt > best_cnt:
                    best_cnt = cnt
                    best_inl = inl
                    best_vx, best_vy = float(cvx), float(cvy)

        # Tikhonov-regularized 2x2 least squares on consensus inliers (strongly regularize lateral vx)
        if best_cnt >= 3:
            u_in = -ux[best_inl]
            v_in = -uy[best_inl]
            b_in = v[best_inl]
            a00 = float(np.dot(u_in, u_in)) + 2.0
            a01 = float(np.dot(u_in, v_in))
            a11 = float(np.dot(v_in, v_in)) + 0.02
            r0 = float(np.dot(u_in, b_in))
            r1 = float(np.dot(v_in, b_in))
            det2 = a00 * a11 - a01 * a01
            if abs(det2) > 1e-6:
                best_vx = float(np.clip((a11 * r0 - a01 * r1) / det2, -4.0, 4.0))
                best_vy = float(np.clip((-a01 * r0 + a00 * r1) / det2, -15.0, 45.0))
                best_cnt = int(np.sum(np.abs(v + best_vx * ux + best_vy * uy) < inlier_thresh))

        return best_vx, best_vy, float(best_cnt) / float(m)

    def update(
        self,
        xr: np.ndarray,
        yr: np.ndarray,
        vr: np.ndarray,
        dt_s: float,
        ego_hint: Optional[EgoHint] = None,
    ) -> EgoState:
        hint = ego_hint or EgoHint()
        dt = float(np.clip(dt_s, 0.005, 0.25))

        # Always evaluate radar RANSAC when enough points exist (used as Tier 2/3 & health check)
        vx_r, vy_r, inl_ratio = self._doppler_ransac(xr, yr, vr)

        has_wheel_spd = math.isfinite(hint.wheel_speed_mps)
        has_tlv5_spd = hint.can_valid and math.isfinite(hint.can_speed_mps)
        has_phone_yaw = math.isfinite(hint.phone_yaw_rate_radps)
        has_gnss = math.isfinite(hint.gnss_speed_mps)

        # Resolve external CAN speed source:
        # Priority 1: Direct VCU CAN wheel speed (trueWheel / VehSpeed_Act, zero radar TLV5 lag)
        #             Resolve unsigned reverse polarity cleanly from Radar RANSAC when in reverse.
        # Priority 2: Radar-reported TLV 5 CAN speed
        if has_wheel_spd:
            w_mag = abs(float(hint.wheel_speed_mps))
            ext_spd = -w_mag if (vy_r < -0.45 and inl_ratio >= 0.45) else w_mag
        elif has_tlv5_spd:
            ext_spd = float(hint.can_speed_mps)
        else:
            ext_spd = float("nan")

        # Count stationary roadside anchor points (|vr| <= 0.50 m/s) & check IMU stillness
        zero_vr_cnt = int(np.sum(np.abs(vr) <= 0.50)) if vr.size > 0 else 0
        imu_still = math.isfinite(hint.phone_gyro_norm_radps) and abs(hint.phone_gyro_norm_radps) < 0.06

        # Watchdog: detect frozen/stuck CAN speed when Radar RANSAC has strong consensus elsewhere.
        # Guard against oncoming large trucks dominating RANSAC while ego is legitimately stopped (D3106):
        # if CAN says ~0 and either IMU is still or >=4 stationary background points exist, never mark stuck!
        if math.isfinite(ext_spd):
            legit_zero = (abs(ext_spd) < 0.25) and (imu_still or zero_vr_cnt >= 4)
            if legit_zero:
                self._can_spd_stuck_streak = 0
                self._can_spd_watchdog_stuck = False
            elif math.isfinite(self._can_spd_prev) and abs(ext_spd - self._can_spd_prev) < 1e-4:
                if inl_ratio >= 0.50 and xr.size >= 8 and abs(vy_r - ext_spd) > 0.85:
                    self._can_spd_stuck_streak += 1
                    if self._can_spd_stuck_streak >= 10:
                        self._can_spd_watchdog_stuck = True
            else:
                if (not self._can_spd_watchdog_stuck) or (abs(vy_r - ext_spd) <= 0.65):
                    self._can_spd_stuck_streak = 0
                    self._can_spd_watchdog_stuck = False
            self._can_spd_prev = ext_spd
        else:
            self._can_spd_stuck_streak = 0
            self._can_spd_watchdog_stuck = False

        has_can_spd = math.isfinite(ext_spd) and (not self._can_spd_watchdog_stuck)

        # Watchdog: catch CAN IMUs stuck at 0.000 without setting TLV5 can_imu_stuck bit
        if has_can_spd and math.isfinite(hint.can_yaw_rate_radps):
            if abs(hint.can_yaw_rate_radps) > 1e-3:
                self._can_yaw_zero_moving_streak = 0
                self._can_yaw_watchdog_stuck = False
            elif abs(ext_spd) > 1.0 and has_phone_yaw and abs(hint.phone_yaw_rate_radps) > 0.06:
                self._can_yaw_zero_moving_streak += 1
                if self._can_yaw_zero_moving_streak >= 8:
                    self._can_yaw_watchdog_stuck = True

        has_can_yaw = (
            hint.can_valid
            and (not hint.can_imu_stuck)
            and (not self._can_yaw_watchdog_stuck)
            and math.isfinite(hint.can_yaw_rate_radps)
        )

        # Tier selection for speed & yaw rate (with Zero-Lag Radar RANSAC complementary fusion)
        ransac_strong = (xr.size >= 8) and (inl_ratio >= 0.48)
        if has_can_spd:
            if ransac_strong and abs(vy_r - ext_spd) <= 1.5:
                # Radar RANSAC has 0 ms lag on the exact chirp frame; blend away IIR/CAN delay!
                w_ran = 0.55 if has_wheel_spd else 0.70
                raw_vy = w_ran * vy_r + (1.0 - w_ran) * ext_spd
            else:
                raw_vy = ext_spd
            raw_vx = 0.0
            if has_can_yaw:
                # Reference repo convention: CAN gyro CW+ -> negate for CCW+
                raw_yaw = -float(hint.can_yaw_rate_radps)
                tier = "can_gyro"
            elif has_phone_yaw:
                raw_yaw = self.profile.phone_yaw_sign * (float(hint.phone_yaw_rate_radps) - self._phone_yaw_bias)
                tier = "can_gyro"
            else:
                raw_yaw = 0.0
                tier = "can_gyro"
        elif has_phone_yaw:
            raw_vx = vx_r if inl_ratio >= 0.35 else self._vx_filt * 0.8
            raw_vy = vy_r if inl_ratio >= 0.35 else self._vy_filt * 0.9
            raw_yaw = self.profile.phone_yaw_sign * (float(hint.phone_yaw_rate_radps) - self._phone_yaw_bias)
            tier = "imu_ransac"
        else:
            raw_vx = vx_r if inl_ratio >= 0.35 else self._vx_filt * 0.8
            raw_vy = vy_r if inl_ratio >= 0.35 else self._vy_filt * 0.9
            raw_yaw = 0.0
            tier = "pure_radar"

        # Smooth ego kinematics:
        # - Direct wheel speed / zero-lag RANSAC fusion tracks instantaneous braking cleanly (alpha_v = 0.88)
        # - Chassis-bolted CAN gyro is clean (alpha_w = 0.65, deadband = 0.012 rad/s)
        # - Windshield-mounted Phone IMU has 10-20 Hz road vibration (+-0.25 rad/s spikes):
        #   apply stronger low-pass filtering (alpha_w = 0.20) so real turns track cleanly
        #   without shaking 40-70 m radar tracks sideways out of their polar azimuth gates!
        using_phone_yaw = (not has_can_yaw) and has_phone_yaw
        alpha_v = 0.88 if has_can_spd else 0.45
        alpha_w = 0.65 if has_can_yaw else (0.20 if using_phone_yaw else 0.40)
        self._vx_filt = alpha_v * raw_vx + (1.0 - alpha_v) * self._vx_filt
        self._vy_filt = alpha_v * raw_vy + (1.0 - alpha_v) * self._vy_filt
        self._yaw_filt = alpha_w * raw_yaw + (1.0 - alpha_w) * self._yaw_filt

        # Deadband tiny gyro drift / mount jitter while driving straight
        yaw_deadband = 0.035 if using_phone_yaw else 0.012
        if abs(self._yaw_filt) < yaw_deadband:
            self._yaw_filt = 0.0

        # Grade-safe ZUPT standstill detection with 3-frame hysteresis
        spd_mag = abs(raw_vy) if has_can_spd else abs(self._vy_filt)
        gyro_mag = (
            abs(hint.phone_gyro_norm_radps)
            if math.isfinite(hint.phone_gyro_norm_radps)
            else abs(raw_yaw)
        )
        gnss_stopped = (not has_gnss) or (hint.gnss_speed_mps < 0.35)

        if has_can_spd:
            cand_stop = (spd_mag < 0.14) and (gyro_mag < 0.06)
            cand_move = (spd_mag > 0.28) or (gyro_mag > 0.10)
        else:
            med_abs_vr = float(np.median(np.abs(vr))) if vr.size >= 4 else 0.0
            # Hold standstill if IMU is quiet and >=4 stationary roadside points anchor world=0
            zupt_hold = self._is_standstill and imu_still and (zero_vr_cnt >= 4) and gnss_stopped
            cand_stop = zupt_hold or ((spd_mag < 0.25) and (med_abs_vr < 0.25) and (gyro_mag < 0.05) and gnss_stopped)
            cand_move = (not zupt_hold) and ((spd_mag > 0.45) or (med_abs_vr > 0.45) or (gyro_mag > 0.09))

        if cand_stop:
            self._stop_streak += 1
            self._move_streak = 0
            if self._stop_streak >= 3:
                self._is_standstill = True
        elif cand_move:
            self._move_streak += 1
            self._stop_streak = 0
            if self._move_streak >= 2:
                self._is_standstill = False

        if self._is_standstill:
            # Learn slow phone gyro zero-bias strictly during verified standstill
            if has_phone_yaw and abs(hint.phone_yaw_rate_radps) < 0.04:
                self._phone_yaw_bias = 0.05 * float(hint.phone_yaw_rate_radps) + 0.95 * self._phone_yaw_bias
            self._vx_filt = 0.0
            self._vy_filt = 0.0
            self._yaw_filt = 0.0
            return EgoState(
                vx_right_mps=0.0,
                vy_fwd_mps=0.0,
                yaw_rate_radps=0.0,
                is_standstill=True,
                source_tier="zupt_locked",
                delta_x_m=0.0,
                delta_y_m=0.0,
                delta_yaw_rad=0.0,
                ransac_inlier_ratio=inl_ratio,
            )

        return EgoState(
            vx_right_mps=self._vx_filt,
            vy_fwd_mps=self._vy_filt,
            yaw_rate_radps=self._yaw_filt,
            is_standstill=False,
            source_tier=tier,
            delta_x_m=self._vx_filt * dt,
            delta_y_m=self._vy_filt * dt,
            delta_yaw_rad=self._yaw_filt * dt,
            ransac_inlier_ratio=inl_ratio,
        )
