#include "ego_motion.hpp"
#include "doppler_ransac.hpp"
#include "../math/scalar_utils.hpp"

#include <cmath>
#include <limits>

namespace rpc {

namespace {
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

RpcEgoState EgoMotionEstimator::update(
    int32_t num_points,
    const float* xr,
    const float* yr,
    const float* vr,
    float dt_s,
    const RpcEgoHint* ego_hint
) {
    const RpcEgoHint hint = (ego_hint != nullptr) ? *ego_hint : make_empty_hint();
    const double dt = clamp_d(static_cast<double>(dt_s), 0.005, 0.25);

    const RansacResult ran = estimate_doppler_ransac(num_points, xr, yr, vr);
    const double vx_r = ran.vx_right_mps;
    const double vy_r = ran.vy_fwd_mps;
    const double inl_ratio = ran.inlier_ratio;

    const bool has_wheel_spd = is_finite_f(hint.wheel_speed_mps);
    const bool has_tlv5_spd = (hint.can_valid != 0) && is_finite_f(hint.can_speed_mps);
    const bool has_phone_yaw = is_finite_f(hint.phone_yaw_rate_radps);
    const bool has_gnss = is_finite_f(hint.gnss_speed_mps);

    double ext_spd = std::numeric_limits<double>::quiet_NaN();
    if (has_wheel_spd) {
        const double w_mag = std::fabs(static_cast<double>(hint.wheel_speed_mps));
        ext_spd = (vy_r < -0.45 && inl_ratio >= 0.45) ? -w_mag : w_mag;
    } else if (has_tlv5_spd) {
        ext_spd = static_cast<double>(hint.can_speed_mps);
    }

    // Count stationary roadside anchor points (|vr| <= 0.50 m/s) & check IMU stillness
    int32_t zero_vr_cnt = 0;
    for (int32_t i = 0; i < num_points; ++i) {
        if (std::fabs(static_cast<double>(vr[i])) <= 0.50) {
            ++zero_vr_cnt;
        }
    }
    const bool imu_still = is_finite_f(hint.phone_gyro_norm_radps) &&
                           std::fabs(static_cast<double>(hint.phone_gyro_norm_radps)) < 0.06;

    // Watchdog for frozen/stuck CAN speed (guard against oncoming truck hijacking RANSAC at standstill)
    if (is_finite_d(ext_spd)) {
        const bool legit_zero = (std::fabs(ext_spd) < 0.25) && (imu_still || zero_vr_cnt >= 4);
        if (legit_zero) {
            can_spd_stuck_streak_ = 0;
            can_spd_watchdog_stuck_ = false;
        } else if (has_can_spd_prev_ && std::fabs(ext_spd - can_spd_prev_) < 1e-4) {
            if (inl_ratio >= 0.50 && num_points >= 8 && std::fabs(vy_r - ext_spd) > 0.85) {
                ++can_spd_stuck_streak_;
                if (can_spd_stuck_streak_ >= 10) {
                    can_spd_watchdog_stuck_ = true;
                }
            }
        } else {
            if (!can_spd_watchdog_stuck_ || std::fabs(vy_r - ext_spd) <= 0.65) {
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

    // Watchdog for silent stuck CAN IMU yaw rate
    if (has_can_spd && is_finite_f(hint.can_yaw_rate_radps)) {
        if (std::fabs(static_cast<double>(hint.can_yaw_rate_radps)) > 1e-3) {
            can_yaw_zero_moving_streak_ = 0;
            can_yaw_watchdog_stuck_ = false;
        } else if (std::fabs(ext_spd) > 1.0 && has_phone_yaw &&
                   std::fabs(static_cast<double>(hint.phone_yaw_rate_radps)) > 0.06) {
            ++can_yaw_zero_moving_streak_;
            if (can_yaw_zero_moving_streak_ >= 8) {
                can_yaw_watchdog_stuck_ = true;
            }
        }
    }

    const bool has_can_yaw = (hint.can_valid != 0) &&
                             (hint.can_imu_stuck == 0) &&
                             (!can_yaw_watchdog_stuck_) &&
                             is_finite_f(hint.can_yaw_rate_radps);

    const bool ransac_strong = (num_points >= 8) && (inl_ratio >= 0.48);
    double raw_vx = 0.0;
    double raw_vy = 0.0;
    double raw_yaw = 0.0;
    int32_t tier = RPC_EGO_TIER_PURE_RADAR;

    if (has_can_spd) {
        if (ransac_strong && std::fabs(vy_r - ext_spd) <= 1.5) {
            const double w_ran = has_wheel_spd ? 0.55 : 0.70;
            raw_vy = w_ran * vy_r + (1.0 - w_ran) * ext_spd;
        } else {
            raw_vy = ext_spd;
        }
        raw_vx = 0.0;
        if (has_can_yaw) {
            raw_yaw = -static_cast<double>(hint.can_yaw_rate_radps);
        } else if (has_phone_yaw) {
            raw_yaw = static_cast<double>(profile_.raw().phone_yaw_sign) *
                      (static_cast<double>(hint.phone_yaw_rate_radps) - phone_yaw_bias_);
        } else {
            raw_yaw = 0.0;
        }
        tier = RPC_EGO_TIER_CAN_GYRO;
    } else if (has_phone_yaw) {
        raw_vx = (inl_ratio >= 0.35) ? vx_r : (vx_filt_ * 0.8);
        raw_vy = (inl_ratio >= 0.35) ? vy_r : (vy_filt_ * 0.9);
        raw_yaw = static_cast<double>(profile_.raw().phone_yaw_sign) *
                  (static_cast<double>(hint.phone_yaw_rate_radps) - phone_yaw_bias_);
        tier = RPC_EGO_TIER_IMU_RANSAC;
    } else {
        raw_vx = (inl_ratio >= 0.35) ? vx_r : (vx_filt_ * 0.8);
        raw_vy = (inl_ratio >= 0.35) ? vy_r : (vy_filt_ * 0.9);
        raw_yaw = 0.0;
        tier = RPC_EGO_TIER_PURE_RADAR;
    }

    const bool using_phone_yaw = (!has_can_yaw) && has_phone_yaw;
    const double alpha_v = has_can_spd ? 0.88 : 0.45;
    const double alpha_w = has_can_yaw ? 0.65 : (using_phone_yaw ? 0.20 : 0.40);
    vx_filt_ = alpha_v * raw_vx + (1.0 - alpha_v) * vx_filt_;
    vy_filt_ = alpha_v * raw_vy + (1.0 - alpha_v) * vy_filt_;
    yaw_filt_ = alpha_w * raw_yaw + (1.0 - alpha_w) * yaw_filt_;

    const double yaw_deadband = using_phone_yaw ? 0.035 : 0.012;
    if (std::fabs(yaw_filt_) < yaw_deadband) {
        yaw_filt_ = 0.0;
    }

    // Grade-safe ZUPT standstill detection with 3-frame hysteresis
    const double spd_mag = has_can_spd ? std::fabs(raw_vy) : std::fabs(vy_filt_);
    const double gyro_mag = is_finite_f(hint.phone_gyro_norm_radps)
                                ? std::fabs(static_cast<double>(hint.phone_gyro_norm_radps))
                                : std::fabs(raw_yaw);
    const bool gnss_stopped = (!has_gnss) || (static_cast<double>(hint.gnss_speed_mps) < 0.35);

    bool cand_stop = false;
    bool cand_move = false;
    if (has_can_spd) {
        cand_stop = (spd_mag < 0.14) && (gyro_mag < 0.06);
        cand_move = (spd_mag > 0.28) || (gyro_mag > 0.10);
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
        const bool zupt_hold = is_standstill_ && imu_still && (zero_vr_cnt >= 4) && gnss_stopped;
        cand_stop = zupt_hold || ((spd_mag < 0.25) && (med_abs_vr < 0.25) && (gyro_mag < 0.05) && gnss_stopped);
        cand_move = (!zupt_hold) && ((spd_mag > 0.45) || (med_abs_vr > 0.45) || (gyro_mag > 0.09));
    }

    if (cand_stop) {
        ++stop_streak_;
        move_streak_ = 0;
        if (stop_streak_ >= 3) {
            is_standstill_ = true;
        }
    } else if (cand_move) {
        ++move_streak_;
        stop_streak_ = 0;
        if (move_streak_ >= 2) {
            is_standstill_ = false;
        }
    }

    RpcEgoState out{};
    out.ransac_inlier_ratio = static_cast<float>(inl_ratio);

    if (is_standstill_) {
        if (has_phone_yaw && std::fabs(static_cast<double>(hint.phone_yaw_rate_radps)) < 0.04) {
            phone_yaw_bias_ = 0.05 * static_cast<double>(hint.phone_yaw_rate_radps) + 0.95 * phone_yaw_bias_;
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
