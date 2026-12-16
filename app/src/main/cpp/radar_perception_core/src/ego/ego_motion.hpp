#pragma once

#include "rpc_types.h"
#include "../profile/sensor_profile.hpp"

namespace rpc {

/**
 * Stage 0: Tiered Ego-Motion Estimator & Grade-Safe ZUPT Standstill Lock.
 * 1:1 mirror of tools/radar_perception_core/ego_motion.py.
 */
class EgoMotionEstimator {
public:
    explicit EgoMotionEstimator(const SensorProfile& profile);

    void reset();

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
    double vx_filt_ = 0.0;
    double vy_filt_ = 0.0;
    double yaw_filt_ = 0.0;
    double phone_yaw_bias_ = 0.0;
    bool is_standstill_ = false;
    int32_t stop_streak_ = 0;
    int32_t move_streak_ = 0;

    int32_t can_yaw_zero_moving_streak_ = 0;
    bool can_yaw_watchdog_stuck_ = false;

    double can_spd_prev_ = 0.0;
    bool has_can_spd_prev_ = false;
    int32_t can_spd_stuck_streak_ = 0;
    bool can_spd_watchdog_stuck_ = false;
};

}  // namespace rpc
