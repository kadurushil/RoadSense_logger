#pragma once

#include "rpc_types.h"
#include "../profile/sensor_profile.hpp"

#include <cstdint>

namespace rpc {

/**
 * Stage 1B: Non-Destructive Geometric Multipath & Artifact Tagger.
 *
 * Implements 6 physics-verified ghost detectors:
 *   0. 3-TX BPM-MIMO elevation phase-inversion grating lobes
 *   1. Azimuth sidelobe
 *   2. Double-bounce (2*R, 2*vr along same ray)
 *   3. Trailing wake behind strong close reflector
 *   4. Mirror-wall reflection outside detected guardrail
 *   5. Parallel-wall vr ~ 0 alley bounce
 *   6. Behind-wall / behind-building dynamic multipath (ZONE_BEYOND_STRUCTURE)
 *
 * Zero dynamic allocation; standalone liftable for embedded DSP/MCU firmware.
 */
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
