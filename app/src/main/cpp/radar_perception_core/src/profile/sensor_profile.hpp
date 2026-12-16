#pragma once

#include "rpc_types.h"

namespace rpc {

/**
 * Calibrated AWR1843BOOST physics evaluator (1:1 mirror of tools/radar_perception_core/profile.py).
 */
class SensorProfile {
public:
    explicit SensorProfile(const RpcProfile* raw = nullptr);

    static RpcProfile make_default_raw();

    const RpcProfile& raw() const { return p_; }

    /** Linearly interpolates empirical two-way azimuth gain roll-off (<= 0 dB). */
    double lookup_two_way_gain_db(double azimuth_deg) const;

    /** Range-CFAR & azimuth-gain compensated Excess SNR (dB). */
    double compute_excess_snr_db(double snr_db, double range_m, double azimuth_deg) const;

    /** Inverse-variance Gaussian decay weight for AWR1843 Z elevation (0 beyond ~1.4 * rmax). */
    double compute_z_trust_weight(double range_m) const;

    /** Empirical polar measurement variances (var_r, var_theta_rad2, var_vr). */
    void polar_measurement_variances(
        double range_m,
        double azimuth_rad,
        double excess_snr_db,
        double& var_r,
        double& var_th,
        double& var_vr
    ) const;

private:
    RpcProfile p_;
};

}  // namespace rpc
