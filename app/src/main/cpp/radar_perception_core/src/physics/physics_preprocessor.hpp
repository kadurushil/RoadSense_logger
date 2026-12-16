#pragma once

#include "rpc_types.h"
#include "../profile/sensor_profile.hpp"

#include <cstdint>

namespace rpc {

/** Internal zero-allocation per-frame point annotations workspace. */
struct PointAnnotationsBuf {
    int32_t count = 0;
    float range_m[RPC_MAX_POINTS];
    float azimuth_rad[RPC_MAX_POINTS];
    float azimuth_deg[RPC_MAX_POINTS];
    float world_vr_mps[RPC_MAX_POINTS];
    float excess_snr_db[RPC_MAX_POINTS];
    float z_trust_weight[RPC_MAX_POINTS];
    uint8_t motion_class[RPC_MAX_POINTS];
    uint8_t multipath_flag[RPC_MAX_POINTS];
    int32_t assigned_track_id[RPC_MAX_POINTS];
    uint8_t clutter_hint[RPC_MAX_POINTS];
    uint8_t scene_zone[RPC_MAX_POINTS];
    uint8_t on_static_wall[RPC_MAX_POINTS];
};

/**
 * Stage 1: Physics Preprocessor (lever-arm world_vr, Excess SNR, Z-trust, static prior &
 * cluster-level FFT-leakage vetoes, plus geometric multipath tagging).
 * 1:1 mirror of tools/radar_perception_core/physics_preprocessor.py.
 */
class PointPhysicsPreprocessor {
public:
    explicit PointPhysicsPreprocessor(const SensorProfile& profile) : profile_(profile) {}

    void process(
        int32_t num_points,
        const float* xr,
        const float* yr,
        const float* zr_up,
        const float* vr,
        const float* snr_db,
        const RpcEgoState& ego,
        float left_guardrail_x,
        float right_guardrail_x,
        const uint8_t* static_occ_prior,
        const uint8_t* zone_grid_prior,
        PointAnnotationsBuf& out
    ) const;

private:
    const SensorProfile& profile_;
};

}  // namespace rpc
