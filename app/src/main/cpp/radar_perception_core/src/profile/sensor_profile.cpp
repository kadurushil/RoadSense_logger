/**
 * ========================================================================================
 * Sensor Noise & Antenna Physics Profile Impl (`src/profile/sensor_profile.cpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Implements calibrated AWR1843BOOST default parameters (`make_default_raw()`),
 *   empirical 25-point azimuth two-way gain lookup (-60° to +60° in 5° steps),
 *   CFAR Excess SNR, Gaussian Z-trust decay, and polar variance calculation.
 *
 * HOW IT WORKS:
 *   - `lookup_two_way_gain_db()` linearly interpolates the gain LUT with edge clamping.
 *   - `compute_excess_snr_db()` subtracts expected range-CFAR threshold and azimuth loss.
 *   - `polar_measurement_variances()` scales base sigmas with SNR and off-boresight angle
 *     so weak / steep-angle detections automatically get larger Kalman `R` matrices.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/profile.py`
 * ========================================================================================
 */

#include "sensor_profile.hpp"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>

namespace rpc {

namespace {
constexpr float kDefaultGainLut[25] = {
    -4.564f, -10.648f, -10.902f, -10.276f, -9.099f, -9.336f, -10.251f, -10.349f,
    -9.011f,  -6.697f,  -2.439f,   0.000f,  0.000f, -0.243f,  -0.467f,  -1.898f,
    -3.146f,  -4.955f,  -7.659f,  -8.258f, -8.868f, -9.595f, -10.068f, -10.484f, -5.721f
};
}  // namespace

RpcProfile SensorProfile::make_default_raw() {
    RpcProfile p{};
    p.sigma_r_m = 0.22f;
    p.sigma_theta_deg_boresight = 1.15f;
    p.sigma_vr_mps_floor = 0.363f;
    p.static_doppler_floor_mps = 0.62f;
    p.moving_world_vr_static_gate_mps = 0.80f;

    p.sigma_z0_m = 0.3463f;
    p.sigma_z_per_meter_range = 0.1254f;
    p.z_reliable_max_range_m = 12.0f;
    p.overhead_z_min_m = 3.85f;
    p.ground_z_max_m = 2.05f;

    p.cfar_snr_ref_db = 21.8f;
    p.cfar_snr_slope_db_per_dec = -4.35f;
    p.lut_len = 25;
    for (int i = 0; i < 25; ++i) {
        p.azimuth_grid_deg[i] = static_cast<float>(-60 + 5 * i);
        p.two_way_gain_lut_db[i] = kDefaultGainLut[i];
    }

    p.foliage_excess_snr_max_db = -2.5f;
    p.foliage_snr_var_min_db2 = 7.0f;
    p.foliage_micro_doppler_min_mps = 0.25f;

    p.sidelobe_dr_m = 0.80f;
    p.sidelobe_dvr_mps = 0.40f;
    p.sidelobe_min_daz_deg = 8.0f;
    p.sidelobe_min_dsnr_db = 10.5f;
    p.double_bounce_dr_m = 1.50f;
    p.double_bounce_dvr_mps = 0.65f;
    p.double_bounce_max_daz_deg = 6.0f;
    p.double_bounce_min_dsnr_db = 5.0f;
    p.wake_behind_min_m = 1.0f;
    p.wake_behind_max_m = 6.5f;
    p.wake_max_daz_deg = 3.5f;
    p.wake_min_dsnr_db = 8.0f;

    p.mount_x_right_m = 0.0f;
    p.mount_y_fwd_m = 1.5f;
    p.phone_yaw_sign = -1.0f;
    p.bpm_unambiguous_vel_mps = 15.18f;
    p.z_sign = -1.0f;

    p.enable_semantic_promotion = 1;
    p.pole_promote_max_d_center_m = 3.5f;
    p.wall_promote_max_d_center_m = 2.2f;
    p.in_path_half_width_m = 1.8f;
    p.adjacent_lane_half_width_m = 4.2f;
    p.stage_b_mode = RPC_STAGE_B_ACTIVE;
    return p;
}

SensorProfile::SensorProfile(const RpcProfile* raw) {
    p_ = (raw != nullptr) ? *raw : make_default_raw();
    if (p_.lut_len <= 0 || p_.lut_len > RPC_AZ_LUT_MAX) {
        p_.lut_len = 25;
        for (int i = 0; i < 25; ++i) {
            p_.azimuth_grid_deg[i] = static_cast<float>(-60 + 5 * i);
            p_.two_way_gain_lut_db[i] = kDefaultGainLut[i];
        }
    }
    for (int i = 0; i < p_.lut_len; ++i) {
        if (p_.two_way_gain_lut_db[i] > 0.0f) {
            p_.two_way_gain_lut_db[i] = 0.0f;
        }
    }
}

double SensorProfile::lookup_two_way_gain_db(double azimuth_deg) const {
    const int n = p_.lut_len;
    if (n <= 0) return 0.0;
    if (azimuth_deg <= static_cast<double>(p_.azimuth_grid_deg[0])) {
        return static_cast<double>(p_.two_way_gain_lut_db[0]);
    }
    if (azimuth_deg >= static_cast<double>(p_.azimuth_grid_deg[n - 1])) {
        return static_cast<double>(p_.two_way_gain_lut_db[n - 1]);
    }
    for (int i = 0; i < n - 1; ++i) {
        const double x0 = static_cast<double>(p_.azimuth_grid_deg[i]);
        const double x1 = static_cast<double>(p_.azimuth_grid_deg[i + 1]);
        if (azimuth_deg <= x1) {
            const double span = x1 - x0;
            const double t = (span > 1e-9) ? ((azimuth_deg - x0) / span) : 0.0;
            const double y0 = static_cast<double>(p_.two_way_gain_lut_db[i]);
            const double y1 = static_cast<double>(p_.two_way_gain_lut_db[i + 1]);
            return y0 + t * (y1 - y0);
        }
    }
    return static_cast<double>(p_.two_way_gain_lut_db[n - 1]);
}

double SensorProfile::compute_excess_snr_db(double snr_db, double range_m, double azimuth_deg) const {
    const double r_safe = (range_m > 1.0) ? range_m : 1.0;
    const double gain_db = lookup_two_way_gain_db(azimuth_deg);
    const double expected_bg = static_cast<double>(p_.cfar_snr_ref_db) +
                               static_cast<double>(p_.cfar_snr_slope_db_per_dec) * std::log10(r_safe / 10.0) +
                               gain_db;
    return snr_db - expected_bg;
}

double SensorProfile::compute_z_trust_weight(double range_m) const {
    const double rmax = (p_.z_reliable_max_range_m > 5.0f) ? static_cast<double>(p_.z_reliable_max_range_m) : 5.0;
    if (range_m > rmax * 1.4) {
        return 0.0;
    }
    const double ratio = range_m / rmax;
    return std::exp(-(ratio * ratio));
}

void SensorProfile::polar_measurement_variances(
    double /*range_m*/,
    double azimuth_rad,
    double excess_snr_db,
    double& var_r,
    double& var_th,
    double& var_vr
) const {
    const double cos_th = std::max(std::fabs(std::cos(azimuth_rad)), 0.35);
    const double snr_scale =
        (excess_snr_db >= -2.0) ? 1.0 : std::min(2.5, 1.0 + 0.15 * (-2.0 - excess_snr_db));
    const double sr = static_cast<double>(p_.sigma_r_m);
    const double st_rad = (static_cast<double>(p_.sigma_theta_deg_boresight) * kDegToRad) / (cos_th * cos_th);
    const double sv = static_cast<double>(p_.sigma_vr_mps_floor);
    var_r = (sr * sr) * snr_scale;
    var_th = (st_rad * st_rad) * snr_scale;
    var_vr = (sv * sv) * snr_scale;
}

}  // namespace rpc
