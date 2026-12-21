/**
 * ========================================================================================
 * Stage 0-B: Tiered Ego-Motion Fusion & ZUPT Impl (`src/ego/ego_motion.cpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Fuses VCU CAN wheel speed (preferred), legacy TLV5 CAN speed, CAN/phone gyro yaw
 *   rate, GNSS speed, and 0 ms-lag Doppler RANSAC into a filtered `RpcEgoState` with
 *   per-frame displacements `(delta_x_m, delta_y_m, delta_yaw_rad)` and standstill lock.
 *
 * HOW IT WORKS:
 *   1. Always executes `estimate_doppler_ransac()` to feed watchdogs and zero-lag blend.
 *   2. Watchdog 1 flags frozen/stuck CAN speed when stationary anchors contradict it.
 *   3. Watchdog 2 flags silent stuck-zero CAN yaw when phone gyro confirms turning.
 *   4. Selects tier (`CAN_GYRO` -> `IMU_RANSAC` -> `PURE_RADAR`), applies asymmetric EMA
 *      smoothing, and enforces yaw deadbands to reject windshield vibration.
 *   5. Runs hysteresis-based Grade-Safe ZUPT (never trusts raw accel magnitude on slopes)
 *      and slowly learns phone gyro zero-bias while verified motionless.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/ego/ego_motion.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.ego`
 * ========================================================================================
 */

#include "ego_motion.hpp"
#include "doppler_ransac.hpp"
#include "tuning_params.hpp"
#include "../math/scalar_utils.hpp"

#include <cmath>
#include <limits>

namespace rpc {

namespace {
// Constructs an all-NaN hint when caller passes nullptr (degrades cleanly to pure radar RANSAC).
RpcEgoHint make_empty_hint() {
    const float nan_f = std::numeric_limits<float>::quiet_NaN();
    RpcEgoHint h{};
    h.can_valid = 0;
    h.can_speed_mps = nan_f;
    h.can_yaw_rate_radps = nan_f;
    h.can_imu_stuck = 0;
    h.phone_yaw_rate_radps = nan_f;
    h.phone_gyro_norm_radps = nan_f;
    h.gnss_speed_mps = nan_f;
    h.wheel_speed_mps = nan_f;
    return h;
}
}  // namespace

EgoMotionEstimator::EgoMotionEstimator(const SensorProfile& profile)
    : profile_(profile) {
    reset();
}

/** Resets EMA states, gyro bias estimate, ZUPT hysteresis streaks, and CAN watchdogs. */
void EgoMotionEstimator::reset() {
    vx_filt_ = 0.0;
    vy_filt_ = 0.0;
    yaw_filt_ = 0.0;
    phone_yaw_bias_ = 0.0;
    is_standstill_ = false;
    stop_streak_ = 0;
    move_streak_ = 0;
    can_yaw_zero_moving_streak_ = 0;
    can_yaw_watchdog_stuck_ = false;
    can_spd_prev_ = 0.0;
    has_can_spd_prev_ = false;
    can_spd_stuck_streak_ = 0;
    can_spd_watchdog_stuck_ = false;
}

/**
 * Updates ego-motion estimate for one radar frame of duration `dt_s` (clamped [5 ms, 250 ms]).
 * `ego_hint` may be nullptr, in which case estimation degrades cleanly to pure-radar RANSAC.
 */
RpcEgoState EgoMotionEstimator::update(
    int32_t num_points,
    const float* xr,
    const float* yr,
    const float* vr,
    float dt_s,
    const RpcEgoHint* ego_hint
) {
    const EgoMotionTuning& t = kTuning.ego;
    const RpcEgoHint hint = (ego_hint != nullptr) ? *ego_hint : make_empty_hint();
    const double dt = clamp_d(static_cast<double>(dt_s), 0.005, 0.25);

    // Always run Doppler RANSAC so watchdogs & zero-lag CAN blending work on every frame
    const RansacResult ran = estimate_doppler_ransac(num_points, xr, yr, vr, t.ransac_inlier_thresh_mps);
    const double vx_r = ran.vx_right_mps;
    const double vy_r = ran.vy_fwd_mps;
    const double inl_ratio = ran.inlier_ratio;

    const bool has_wheel_spd = is_finite_f(hint.wheel_speed_mps);
    const bool has_tlv5_spd = (hint.can_valid != 0) && is_finite_f(hint.can_speed_mps);
    const bool has_phone_yaw = is_finite_f(hint.phone_yaw_rate_radps);
    const bool has_gnss = is_finite_f(hint.gnss_speed_mps);

    // Resolve external CAN speed (prefer direct VCU wheel speed over lagged TLV5 echo)
    double ext_spd = std::numeric_limits<double>::quiet_NaN();
    if (has_wheel_spd) {
        const double w_mag = std::fabs(static_cast<double>(hint.wheel_speed_mps));
        // Unsigned wheel speed: flip sign negative when RANSAC strongly confirms reverse motion
        ext_spd = (vy_r < t.wheel_reverse_vy_thresh_mps && inl_ratio >= t.wheel_reverse_min_inlier)
                      ? -w_mag
                      : w_mag;
    } else if (has_tlv5_spd) {
        ext_spd = static_cast<double>(hint.can_speed_mps);
    }

    // Count stationary roadside anchors (|vr| <= zero_vr_thresh_mps) & check IMU stillness
    int32_t zero_vr_cnt = 0;
    for (int32_t i = 0; i < num_points; ++i) {
        if (std::fabs(static_cast<double>(vr[i])) <= t.zero_vr_thresh_mps) {
            ++zero_vr_cnt;
        }
    }
    const bool imu_still = is_finite_f(hint.phone_gyro_norm_radps) &&
                           std::fabs(static_cast<double>(hint.phone_gyro_norm_radps)) < t.imu_still_gyro_radps;

    // Watchdog 1: Frozen/stuck CAN speed (protects against oncoming truck hijacking RANSAC at stop)
    if (is_finite_d(ext_spd)) {
        const bool legit_zero = (std::fabs(ext_spd) < t.can_legit_zero_spd_mps) &&
                                (imu_still || zero_vr_cnt >= t.zero_vr_min_anchors);
        if (legit_zero) {
            can_spd_stuck_streak_ = 0;
            can_spd_watchdog_stuck_ = false;
        } else if (has_can_spd_prev_ && std::fabs(ext_spd - can_spd_prev_) < t.can_spd_stuck_eps_mps) {
            if (inl_ratio >= t.can_spd_stuck_min_inlier &&
                num_points >= t.can_spd_stuck_min_pts &&
                std::fabs(vy_r - ext_spd) > t.can_spd_stuck_diff_mps) {
                ++can_spd_stuck_streak_;
                if (can_spd_stuck_streak_ >= t.can_spd_stuck_streak) {
                    can_spd_watchdog_stuck_ = true;
                }
            }
        } else {
            if (!can_spd_watchdog_stuck_ || std::fabs(vy_r - ext_spd) <= t.can_spd_recover_diff_mps) {
                can_spd_stuck_streak_ = 0;
                can_spd_watchdog_stuck_ = false;
            }
        }
        can_spd_prev_ = ext_spd;
        has_can_spd_prev_ = true;
    } else {
        can_spd_stuck_streak_ = 0;
        can_spd_watchdog_stuck_ = false;
    }

    const bool has_can_spd = is_finite_d(ext_spd) && (!can_spd_watchdog_stuck_);

    // Watchdog 2: Silent stuck-zero CAN IMU yaw rate during actual turns
    if (has_can_spd && is_finite_f(hint.can_yaw_rate_radps)) {
        if (std::fabs(static_cast<double>(hint.can_yaw_rate_radps)) > t.can_yaw_active_eps_radps) {
            can_yaw_zero_moving_streak_ = 0;
            can_yaw_watchdog_stuck_ = false;
        } else if (std::fabs(ext_spd) > t.can_yaw_stuck_min_spd_mps &&
                   has_phone_yaw &&
                   std::fabs(static_cast<double>(hint.phone_yaw_rate_radps)) > t.can_yaw_stuck_phone_min_radps) {
            ++can_yaw_zero_moving_streak_;
            if (can_yaw_zero_moving_streak_ >= t.can_yaw_stuck_streak) {
                can_yaw_watchdog_stuck_ = true;
            }
        }
    }

    const bool has_can_yaw = (hint.can_valid != 0) &&
                             (hint.can_imu_stuck == 0) &&
                             (!can_yaw_watchdog_stuck_) &&
                             is_finite_f(hint.can_yaw_rate_radps);

    // Tier selection & zero-lag complementary RANSAC blending
    const bool ransac_strong = (num_points >= t.ransac_strong_min_pts) && (inl_ratio >= t.ransac_strong_min_inlier);
    double raw_vx = 0.0;
    double raw_vy = 0.0;
    double raw_yaw = 0.0;
    int32_t tier = RPC_EGO_TIER_PURE_RADAR;

    if (has_can_spd) {
        if (ransac_strong && std::fabs(vy_r - ext_spd) <= t.ransac_blend_max_diff_mps) {
            const double w_ran = has_wheel_spd ? t.ransac_blend_wheel_weight : t.ransac_blend_tlv5_weight;
            raw_vy = w_ran * vy_r + (1.0 - w_ran) * ext_spd;
        } else {
            raw_vy = ext_spd;
        }
        raw_vx = 0.0;
        if (has_can_yaw) {
            raw_yaw = -static_cast<double>(hint.can_yaw_rate_radps);  // CW+ CAN gyro -> CCW+ Radar ISO
        } else if (has_phone_yaw) {
            raw_yaw = static_cast<double>(profile_.raw().phone_yaw_sign) *
                      (static_cast<double>(hint.phone_yaw_rate_radps) - phone_yaw_bias_);
        } else {
            raw_yaw = 0.0;
        }
        tier = RPC_EGO_TIER_CAN_GYRO;
    } else if (has_phone_yaw) {
        raw_vx = (inl_ratio >= t.ransac_fallback_min_inlier) ? vx_r : (vx_filt_ * t.ransac_fallback_vx_decay);
        raw_vy = (inl_ratio >= t.ransac_fallback_min_inlier) ? vy_r : (vy_filt_ * t.ransac_fallback_vy_decay);
        raw_yaw = static_cast<double>(profile_.raw().phone_yaw_sign) *
                  (static_cast<double>(hint.phone_yaw_rate_radps) - phone_yaw_bias_);
        tier = RPC_EGO_TIER_IMU_RANSAC;
    } else {
        raw_vx = (inl_ratio >= t.ransac_fallback_min_inlier) ? vx_r : (vx_filt_ * t.ransac_fallback_vx_decay);
        raw_vy = (inl_ratio >= t.ransac_fallback_min_inlier) ? vy_r : (vy_filt_ * t.ransac_fallback_vy_decay);
        raw_yaw = 0.0;
        tier = RPC_EGO_TIER_PURE_RADAR;
    }

    // Asymmetric EMA smoothing (heavier low-pass on windshield Phone IMU to reject road vibration)
    const bool using_phone_yaw = (!has_can_yaw) && has_phone_yaw;
    const double alpha_v = has_can_spd ? t.alpha_v_can : t.alpha_v_radar;
    const double alpha_w = has_can_yaw ? t.alpha_w_can : (using_phone_yaw ? t.alpha_w_phone : t.alpha_w_fallback);
    vx_filt_ = alpha_v * raw_vx + (1.0 - alpha_v) * vx_filt_;
    vy_filt_ = alpha_v * raw_vy + (1.0 - alpha_v) * vy_filt_;
    yaw_filt_ = alpha_w * raw_yaw + (1.0 - alpha_w) * yaw_filt_;

    const double yaw_deadband = using_phone_yaw ? t.yaw_deadband_phone_radps : t.yaw_deadband_can_radps;
    if (std::fabs(yaw_filt_) < yaw_deadband) {
        yaw_filt_ = 0.0;
    }

    // Grade-safe ZUPT standstill detection with hysteresis (never uses raw accel magnitude)
    const double spd_mag = has_can_spd ? std::fabs(raw_vy) : std::fabs(vy_filt_);
    const double gyro_mag = is_finite_f(hint.phone_gyro_norm_radps)
                                ? std::fabs(static_cast<double>(hint.phone_gyro_norm_radps))
                                : std::fabs(raw_yaw);
    const bool gnss_stopped = (!has_gnss) || (static_cast<double>(hint.gnss_speed_mps) < t.gnss_stopped_mps);

    bool cand_stop = false;
    bool cand_move = false;
    if (has_can_spd) {
        cand_stop = (spd_mag < t.zupt_can_stop_spd_mps) && (gyro_mag < t.zupt_can_stop_gyro_radps);
        cand_move = (spd_mag > t.zupt_can_move_spd_mps) || (gyro_mag > t.zupt_can_move_gyro_radps);
    } else {
        double med_abs_vr = 0.0;
        if (num_points >= 4) {
            const int32_t m = (num_points > RPC_MAX_POINTS) ? RPC_MAX_POINTS : num_points;
            double abs_buf[RPC_MAX_POINTS];
            for (int32_t i = 0; i < m; ++i) {
                abs_buf[i] = std::fabs(static_cast<double>(vr[i]));
            }
            med_abs_vr = compute_median_inplace(abs_buf, m);
        }
        const bool zupt_hold = is_standstill_ && imu_still && (zero_vr_cnt >= t.zero_vr_min_anchors) && gnss_stopped;
        cand_stop = zupt_hold || ((spd_mag < t.zupt_radar_stop_spd_mps) &&
                                  (med_abs_vr < t.zupt_radar_stop_med_vr_mps) &&
                                  (gyro_mag < t.zupt_radar_stop_gyro_radps) &&
                                  gnss_stopped);
        cand_move = (!zupt_hold) && ((spd_mag > t.zupt_radar_move_spd_mps) ||
                                     (med_abs_vr > t.zupt_radar_move_med_vr_mps) ||
                                     (gyro_mag > t.zupt_radar_move_gyro_radps));
    }

    if (cand_stop) {
        ++stop_streak_;
        move_streak_ = 0;
        if (stop_streak_ >= t.zupt_stop_streak) {
            is_standstill_ = true;
        }
    } else if (cand_move) {
        ++move_streak_;
        stop_streak_ = 0;
        if (move_streak_ >= t.zupt_move_streak) {
            is_standstill_ = false;
        }
    }

    RpcEgoState out{};
    out.ransac_inlier_ratio = static_cast<float>(inl_ratio);

    if (is_standstill_) {
        // Slowly learn phone gyro zero-bias while verified physically motionless
        if (has_phone_yaw && std::fabs(static_cast<double>(hint.phone_yaw_rate_radps)) < t.phone_gyro_bias_max_radps) {
            phone_yaw_bias_ = t.phone_gyro_bias_alpha * static_cast<double>(hint.phone_yaw_rate_radps) +
                              (1.0 - t.phone_gyro_bias_alpha) * phone_yaw_bias_;
        }
        vx_filt_ = 0.0;
        vy_filt_ = 0.0;
        yaw_filt_ = 0.0;
        out.is_standstill = 1;
        out.source_tier = RPC_EGO_TIER_ZUPT_LOCKED;
        return out;
    }

    out.vx_right_mps = static_cast<float>(vx_filt_);
    out.vy_fwd_mps = static_cast<float>(vy_filt_);
    out.yaw_rate_radps = static_cast<float>(yaw_filt_);
    out.is_standstill = 0;
    out.source_tier = tier;
    out.delta_x_m = static_cast<float>(vx_filt_ * dt);
    out.delta_y_m = static_cast<float>(vy_filt_ * dt);
    out.delta_yaw_rad = static_cast<float>(yaw_filt_ * dt);
    return out;
}

}  // namespace rpc
