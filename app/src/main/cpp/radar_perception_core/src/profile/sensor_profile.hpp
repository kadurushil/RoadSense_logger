#pragma once

/**
 * ========================================================================================
 * Sensor Noise & Antenna Physics Profile (`src/profile/sensor_profile.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Wraps `RpcProfile` and evaluates calibrated AWR1843BOOST physics models:
 *   two-way azimuth gain LUT, range-CFAR Excess SNR, elevation Z trust weight, and
 *   range/SNR-dependent polar measurement variances `(var_r, var_theta, var_vr)`.
 *
 * HOW IT WORKS:
 *   - Holds empirical sensor constants loaded from `RpcProfile` (or calibrated defaults
 *     from `make_default_raw()`).
 *   - Clamps two-way azimuth gain LUT entries to `<= 0 dB` so off-boresight compensation
 *     never artificially attenuates SNR.
 *   - Feeds adaptive variances into Stage 1 (physics filter), Stage 2A (DOGMa grid),
 *     Stage 2B (Polar DBSCAN & IMM-EKF), and `track_promoter`.
 *
 * VS. OLD ONBOARD TI TLV3 TRACKER:
 *   The legacy TI tracker assumed constant isotropic measurement noise and ignored
 *   AWR1843 azimuth gain roll-off, CFAR range floors, and elevation collapse beyond 12 m.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/profile.py`
 * TUNING:        `include/tuning_params.hpp` (algorithmic gates); `make_default_raw()`
 *                in `sensor_profile.cpp` (empirical sensor physics constants)
 * ========================================================================================
 */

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
