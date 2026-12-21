#pragma once

/**
 * ========================================================================================
 * Stage 1: Physics Preprocessor & Motion Classifier (`src/physics/physics_preprocessor.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Annotates raw detections with polar coordinates, lever-arm compensated `world_vr`,
 *   Range-CFAR & azimuth-gain compensated Excess SNR, Z-trust weights, motion class
 *   (`STATIC` / `DYNAMIC` / `JITTER_AMBIGUOUS`), and 6-detector multipath flags.
 *
 * VS. OLD ONBOARD TI TLV3 TRACKER:
 *   Compensates -3.1 dB/dec Range-CFAR & off-boresight roll-off, applies lever-arm
 *   compensation on turns, blocks BPM-folded walls, and vetoes Doppler FFT leakage
 *   around bright parked cars before clustering runs.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/physics/physics_preprocessor.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.physics` & `RpcProfile`
 * ========================================================================================
 */

#include "rpc_types.h"
#include "../profile/sensor_profile.hpp"

#include <cstdint>

namespace rpc {

/** Pre-allocated Structure-of-Arrays (SoA) per-frame annotations workspace (zero heap). */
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

class PointPhysicsPreprocessor {
public:
    explicit PointPhysicsPreprocessor(const SensorProfile& profile) : profile_(profile) {}

    /** Populates `out` with per-point physics annotations and multipath flags. */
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
