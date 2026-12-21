#pragma once

/**
 * ========================================================================================
 * Stage 0: Tiered Ego-Motion Estimator & Grade-Safe ZUPT Lock (`src/ego/ego_motion.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Fuses VCU CAN wheel speed, radar TLV5 CAN, Phone 200 Hz IMU gyro, GNSS speed, and
 *   pure-radar Doppler RANSAC into the authoritative per-frame `RpcEgoState`.
 *
 * HOW IT WORKS:
 *   - Priority: Tier 1 (`can_gyro`: wheel/TLV5 + 0 ms RANSAC blend + CAN/Phone gyro) ->
 *     Tier 2 (`imu_ransac`: Phone gyro + RANSAC) -> Tier 3 (`pure_radar`: RANSAC only).
 *   - Stuck-CAN watchdogs detect frozen speed or silent zero-locked IMU and fall back safely.
 *   - Grade-Safe ZUPT (never uses raw accelerometer magnitude) locks frame deltas to 0.0
 *     with hysteresis so the DOGMa grid has zero drift at traffic lights.
 *
 * VS. OLD ONBOARD TI TLV3 TRACKER:
 *   Eliminates 0.5-1.0s braking lag, traffic-light drift, and stuck-IMU track smearing.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/ego/ego_motion.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.ego`
 * ========================================================================================
 */

#include "rpc_types.h"
#include "../profile/sensor_profile.hpp"

namespace rpc {

class EgoMotionEstimator {
public:
    explicit EgoMotionEstimator(const SensorProfile& profile);

    /** Resets EMA filters, gyro bias, standstill lock, and stuck-CAN watchdog streaks. */
    void reset();

    /** Computes frame ego kinematics and frame-to-frame sensor displacement deltas. */
    RpcEgoState update(
        int32_t num_points,
        const float* xr,
        const float* yr,
        const float* vr,
        float dt_s,
        const RpcEgoHint* ego_hint
    );

private:
    const SensorProfile& profile_;

    // Filtered ego kinematics & online phone gyro zero-bias (learned strictly at ZUPT standstill)
    double vx_filt_ = 0.0;
    double vy_filt_ = 0.0;
    double yaw_filt_ = 0.0;
    double phone_yaw_bias_ = 0.0;

    // ZUPT standstill state machine & hysteresis counters
    bool is_standstill_ = false;
    int32_t stop_streak_ = 0;
    int32_t move_streak_ = 0;

    // Runtime watchdog for silent stuck-zero CAN IMU yaw rate
    int32_t can_yaw_zero_moving_streak_ = 0;
    bool can_yaw_watchdog_stuck_ = false;

    // Runtime watchdog for frozen/stuck CAN speed
    double can_spd_prev_ = 0.0;
    bool has_can_spd_prev_ = false;
    int32_t can_spd_stuck_streak_ = 0;
    bool can_spd_watchdog_stuck_ = false;
};

}  // namespace rpc
