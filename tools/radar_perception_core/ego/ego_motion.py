"""
========================================================================================
Stage 0: Tiered Ego-Motion Estimator & Grade-Safe ZUPT Lock (`ego/ego_motion.py`)
========================================================================================

WHAT THIS FILE DOES:
  Produces the authoritative per-frame `EgoState` (vx, vy, yaw_rate, standstill flag,
  frame-to-frame deltas `delta_x_m`, `delta_y_m`, `delta_yaw_rad`) used by every
  downstream stage for world-velocity compensation and DOGMa occupancy grid warping.

HOW IT WORKS:
  1. Tier Priority:
       - Tier 1 (`can_gyro`): Direct VCU CAN wheel speed (or TLV5 fallback) blended with
         0 ms-lag Doppler RANSAC + CAN gyro (or Phone 200 Hz IMU fallback).
       - Tier 2 (`imu_ransac`): Phone 200 Hz IMU yaw rate + Doppler RANSAC speed.
       - Tier 3 (`pure_radar`): Pure Doppler RANSAC `(vx, vy)` with straight-ahead yaw.
  2. Runtime Stuck-CAN Watchdogs: Detects frozen CAN speed (e.g. stuck at non-zero value)
     or silent stuck-zero CAN IMU (`can_yaw == 0` during turns) and automatically demotes
     the faulty CAN channel.
  3. Grade-Safe ZUPT Standstill Lock: Uses CAN/RANSAC speed + gyro norm (never raw
     accelerometer magnitude, which fails on slopes/braking) with 3-frame stop / 2-frame
     move hysteresis, locking deltas to exact 0.0 and learning phone gyro zero-bias.

HOW THIS DIFFERS FROM / EXCELS OVER THE OLD ONBOARD TI TLV3 TRACKER:
  - Old tracker: blindly trusted TLV5 CAN speed/yaw, causing 0.5-1.0s braking lag,
    occupancy drift at traffic lights, and catastrophic track smearing on stuck-IMU drives.
  - Custom tracker: 0 ms-lag RANSAC blending eliminates braking ghosts; ZUPT guarantees
    zero occupancy grid drift at standstill; watchdogs survive real-world CAN/IMU faults.

C++ MIRROR: `app/src/main/cpp/radar_perception_core/src/ego/ego_motion.cpp`
TUNING:     `tuning.py -> EgoMotionTuning`
========================================================================================
"""

from __future__ import annotations

import math
from typing import Optional, Tuple

import numpy as np

from ..data_models import EgoHint, EgoState
from ..profile import RadarSensorProfile
from ..tuning import DEFAULT_TUNING, EgoMotionTuning
from .doppler_ransac import estimate_ego_doppler_ransac


class EgoMotionEstimator:
    """Stateful, Kotlin/C++-ready tiered ego-motion estimator with deterministic RANSAC & ZUPT."""

    def __init__(
        self,
        profile: RadarSensorProfile,
        tuning: Optional[EgoMotionTuning] = None,
    ) -> None:
        self.profile = profile
        self.tuning = tuning or DEFAULT_TUNING.ego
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
        """Backward-compatible wrapper delegating to `estimate_ego_doppler_ransac`."""
        return estimate_ego_doppler_ransac(xr, yr, vr, inlier_thresh=inlier_thresh)

    def update(
        self,
        xr: np.ndarray,
        yr: np.ndarray,
        vr: np.ndarray,
        dt_s: float,
        ego_hint: Optional[EgoHint] = None,
    ) -> EgoState:
        t = self.tuning
        hint = ego_hint or EgoHint()
        dt = float(np.clip(dt_s, 0.005, 0.25))

        # Always evaluate radar RANSAC when enough points exist (used as Tier 2/3 & health check)
        vx_r, vy_r, inl_ratio = estimate_ego_doppler_ransac(xr, yr, vr, tuning=t)

        has_wheel_spd = math.isfinite(hint.wheel_speed_mps)
        has_tlv5_spd = hint.can_valid and math.isfinite(hint.can_speed_mps)
        has_phone_yaw = math.isfinite(hint.phone_yaw_rate_radps)
        has_gnss = math.isfinite(hint.gnss_speed_mps)

        # Priority 1: Direct VCU CAN wheel speed (zero TLV5 lag); Priority 2: TLV 5 CAN speed
        if has_wheel_spd:
            w_mag = abs(float(hint.wheel_speed_mps))
            is_rev = (vy_r < t.wheel_reverse_vy_thresh_mps) and (inl_ratio >= t.wheel_reverse_min_inlier)
            ext_spd = -w_mag if is_rev else w_mag
        elif has_tlv5_spd:
            ext_spd = float(hint.can_speed_mps)
        else:
            ext_spd = float("nan")

        zero_vr_cnt = int(np.sum(np.abs(vr) <= t.zero_vr_thresh_mps)) if vr.size > 0 else 0
        imu_still = math.isfinite(hint.phone_gyro_norm_radps) and abs(hint.phone_gyro_norm_radps) < t.imu_still_gyro_radps

        # Watchdog: detect frozen/stuck CAN speed when Radar RANSAC has strong consensus elsewhere
        if math.isfinite(ext_spd):
            legit_zero = (abs(ext_spd) < t.can_legit_zero_spd_mps) and (
                imu_still or zero_vr_cnt >= t.zero_vr_min_anchors
            )
            if legit_zero:
                self._can_spd_stuck_streak = 0
                self._can_spd_watchdog_stuck = False
            elif math.isfinite(self._can_spd_prev) and abs(ext_spd - self._can_spd_prev) < t.can_spd_stuck_eps_mps:
                if (
                    inl_ratio >= t.can_spd_stuck_min_inlier
                    and xr.size >= t.can_spd_stuck_min_pts
                    and abs(vy_r - ext_spd) > t.can_spd_stuck_diff_mps
                ):
                    self._can_spd_stuck_streak += 1
                    if self._can_spd_stuck_streak >= t.can_spd_stuck_streak:
                        self._can_spd_watchdog_stuck = True
            else:
                if (not self._can_spd_watchdog_stuck) or (abs(vy_r - ext_spd) <= t.can_spd_recover_diff_mps):
                    self._can_spd_stuck_streak = 0
                    self._can_spd_watchdog_stuck = False
            self._can_spd_prev = ext_spd
        else:
            self._can_spd_stuck_streak = 0
            self._can_spd_watchdog_stuck = False

        has_can_spd = math.isfinite(ext_spd) and (not self._can_spd_watchdog_stuck)

        # Watchdog: catch CAN IMUs stuck at 0.000 without setting TLV5 can_imu_stuck bit
        if has_can_spd and math.isfinite(hint.can_yaw_rate_radps):
            if abs(hint.can_yaw_rate_radps) > t.can_yaw_active_eps_radps:
                self._can_yaw_zero_moving_streak = 0
                self._can_yaw_watchdog_stuck = False
            elif (
                abs(ext_spd) > t.can_yaw_stuck_min_spd_mps
                and has_phone_yaw
                and abs(hint.phone_yaw_rate_radps) > t.can_yaw_stuck_phone_min_radps
            ):
                self._can_yaw_zero_moving_streak += 1
                if self._can_yaw_zero_moving_streak >= t.can_yaw_stuck_streak:
                    self._can_yaw_watchdog_stuck = True

        has_can_yaw = (
            hint.can_valid
            and (not hint.can_imu_stuck)
            and (not self._can_yaw_watchdog_stuck)
            and math.isfinite(hint.can_yaw_rate_radps)
        )

        # Tier selection for speed & yaw rate (with Zero-Lag Radar RANSAC complementary fusion)
        ransac_strong = (xr.size >= t.ransac_strong_min_pts) and (inl_ratio >= t.ransac_strong_min_inlier)
        if has_can_spd:
            if ransac_strong and abs(vy_r - ext_spd) <= t.ransac_blend_max_diff_mps:
                w_ran = t.ransac_blend_wheel_weight if has_wheel_spd else t.ransac_blend_tlv5_weight
                raw_vy = w_ran * vy_r + (1.0 - w_ran) * ext_spd
            else:
                raw_vy = ext_spd
            raw_vx = 0.0
            if has_can_yaw:
                raw_yaw = -float(hint.can_yaw_rate_radps)
                tier = "can_gyro"
            elif has_phone_yaw:
                raw_yaw = self.profile.phone_yaw_sign * (float(hint.phone_yaw_rate_radps) - self._phone_yaw_bias)
                tier = "can_gyro"
            else:
                raw_yaw = 0.0
                tier = "can_gyro"
        elif has_phone_yaw:
            raw_vx = vx_r if inl_ratio >= t.ransac_fallback_min_inlier else self._vx_filt * t.ransac_fallback_vx_decay
            raw_vy = vy_r if inl_ratio >= t.ransac_fallback_min_inlier else self._vy_filt * t.ransac_fallback_vy_decay
            raw_yaw = self.profile.phone_yaw_sign * (float(hint.phone_yaw_rate_radps) - self._phone_yaw_bias)
            tier = "imu_ransac"
        else:
            raw_vx = vx_r if inl_ratio >= t.ransac_fallback_min_inlier else self._vx_filt * t.ransac_fallback_vx_decay
            raw_vy = vy_r if inl_ratio >= t.ransac_fallback_min_inlier else self._vy_filt * t.ransac_fallback_vy_decay
            raw_yaw = 0.0
            tier = "pure_radar"

        using_phone_yaw = (not has_can_yaw) and has_phone_yaw
        alpha_v = t.alpha_v_can if has_can_spd else t.alpha_v_radar
        alpha_w = t.alpha_w_can if has_can_yaw else (t.alpha_w_phone if using_phone_yaw else t.alpha_w_fallback)
        self._vx_filt = alpha_v * raw_vx + (1.0 - alpha_v) * self._vx_filt
        self._vy_filt = alpha_v * raw_vy + (1.0 - alpha_v) * self._vy_filt
        self._yaw_filt = alpha_w * raw_yaw + (1.0 - alpha_w) * self._yaw_filt

        yaw_deadband = t.yaw_deadband_phone_radps if using_phone_yaw else t.yaw_deadband_can_radps
        if abs(self._yaw_filt) < yaw_deadband:
            self._yaw_filt = 0.0

        # Grade-safe ZUPT standstill detection with hysteresis
        spd_mag = abs(raw_vy) if has_can_spd else abs(self._vy_filt)
        gyro_mag = abs(hint.phone_gyro_norm_radps) if math.isfinite(hint.phone_gyro_norm_radps) else abs(raw_yaw)
        gnss_stopped = (not has_gnss) or (hint.gnss_speed_mps < t.gnss_stopped_mps)

        if has_can_spd:
            cand_stop = (spd_mag < t.zupt_can_stop_spd_mps) and (gyro_mag < t.zupt_can_stop_gyro_radps)
            cand_move = (spd_mag > t.zupt_can_move_spd_mps) or (gyro_mag > t.zupt_can_move_gyro_radps)
        else:
            med_abs_vr = float(np.median(np.abs(vr))) if vr.size >= 4 else 0.0
            zupt_hold = (
                self._is_standstill
                and imu_still
                and (zero_vr_cnt >= t.zero_vr_min_anchors)
                and gnss_stopped
            )
            cand_stop = zupt_hold or (
                (spd_mag < t.zupt_radar_stop_spd_mps)
                and (med_abs_vr < t.zupt_radar_stop_med_vr_mps)
                and (gyro_mag < t.zupt_radar_stop_gyro_radps)
                and gnss_stopped
            )
            cand_move = (not zupt_hold) and (
                (spd_mag > t.zupt_radar_move_spd_mps)
                or (med_abs_vr > t.zupt_radar_move_med_vr_mps)
                or (gyro_mag > t.zupt_radar_move_gyro_radps)
            )

        if cand_stop:
            self._stop_streak += 1
            self._move_streak = 0
            if self._stop_streak >= t.zupt_stop_streak:
                self._is_standstill = True
        elif cand_move:
            self._move_streak += 1
            self._stop_streak = 0
            if self._move_streak >= t.zupt_move_streak:
                self._is_standstill = False

        if self._is_standstill:
            if has_phone_yaw and abs(hint.phone_yaw_rate_radps) < t.phone_gyro_bias_max_radps:
                self._phone_yaw_bias = (
                    t.phone_gyro_bias_alpha * float(hint.phone_yaw_rate_radps)
                    + (1.0 - t.phone_gyro_bias_alpha) * self._phone_yaw_bias
                )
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
