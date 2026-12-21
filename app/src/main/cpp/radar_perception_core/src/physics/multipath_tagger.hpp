#pragma once

/**
 * ========================================================================================
 * Stage 1-B: Non-Destructive Geometric Multipath Tagger (`src/physics/multipath_tagger.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Annotates each radar point with a `RPC_MULTIPATH_*` flag without deleting points:
 *     0. 3-TX BPM-MIMO TX2 elevation phase-inversion grating lobes
 *     1. Azimuth sidelobe (same range/Doppler, dimmer by >= 10.5 dB, |dAz| > 8 deg)
 *     2. Double-bounce (2*R, 2*vr along same azimuth ray)
 *     3. Trailing wake behind strong close reflector
 *     4. Mirror-wall reflection outside detected guardrail
 *     5. Parallel-wall vr ~ 0 alley bounce while moving
 *     6. Behind-wall / behind-building dynamic multipath (`RPC_ZONE_BEYOND_STRUCTURE`)
 *
 * VS. OLD ONBOARD / LEGACY REFLECTION FILTER:
 *   Legacy `detectAndFilterReflections.py` deleted 33.3% of real side-by-side vehicles.
 *   Asymmetric dSNR margins preserve equal-strength cars 100%, and tags remain non-destructive.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/physics/multipath_tagger.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.physics` & `RpcProfile`
 * ========================================================================================
 */

#include "rpc_types.h"
#include "../profile/sensor_profile.hpp"

#include <cstdint>

namespace rpc {

void tag_multipath_artifacts(
    int32_t n,
    const float* xr,
    const float* yr,
    const float* zr_up,
    const float* vr,
    const float* snr_db,
    const float* range_m,
    const float* az_deg,
    const float* world_vr,
    const float* excess_snr,
    const uint8_t* motion_class,
    const uint8_t* on_static_wall,
    const uint8_t* scene_zone,
    double ego_spd,
    float left_guardrail_x,
    float right_guardrail_x,
    const SensorProfile& profile,
    uint8_t* out_multipath_flag,
    uint8_t* out_clutter_hint
);

}  // namespace rpc
