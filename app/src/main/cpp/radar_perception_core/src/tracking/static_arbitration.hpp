#pragma once

/**
 * ========================================================================================
 * Stage 2B-3: DOGMa Static-vs-Dynamic Arbitration (`src/tracking/static_arbitration.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Resolves ambiguity between moving Dynamic tracks (`D*`) and confirmed static
 *   structures/objects (`WALL`, `BUILDING`, `FOLIAGE_CURB`, `POLE_EXEMPT`, `S*`, `HARD_GUARD`).
 *
 * VS. OLD ONBOARD TI TLV3 TRACKER:
 *   Old tracker had zero static occupancy awareness, causing stationary walls/parked cars
 *   to spawn false "moving" dynamic tracks whenever Doppler jittered.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/tracking/static_arbitration.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.gtrack`
 * ========================================================================================
 */

#include "rpc_types.h"
#include "../scene/road_corridor.hpp"

#include <cstdint>

namespace rpc {

/** Returns 2 = architectural structure, 1 = road static object, 0 = clear open road. */
int32_t classify_static_overlap(
    double px,
    double py,
    const RoadCorridorBuf* road_corridor,
    const RpcTrackOutput* static_tracks,
    int32_t num_static_tracks,
    const float* occ_log_odds,
    const float* occ_hits,
    const uint8_t* occ_cell_class
);

/** Returns true if a new D* birth cluster is strong enough to override static overlap. */
bool allow_dynamic_birth_on_static(
    int32_t overlap_level,
    int32_t cluster_size,
    double mean_wvr,
    double excess_snr_db
);

/** Returns true if an active D* track should be pruned by Stage 6B static dominance. */
bool should_prune_by_static_dominance(
    int32_t overlap_level,
    double world_spd,
    int32_t hits,
    int32_t age,
    double max_world_disp_m,
    bool is_promoted_crossing
);

}  // namespace rpc
