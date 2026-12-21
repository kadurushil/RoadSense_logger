#pragma once

/**
 * ========================================================================================
 * Stage 2D: Semantic Track Promotion & ADAS Gate (`src/scene/track_promoter.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Assembles the final non-overlapping output track list for ADAS controllers & Foxglove:
 *   enriches dynamic (D1..) / static (S10001+) tracks with median `z`, `adas_zone`, semantic `class_hint`, and
 *   `class_confidence_pct`; consolidates S* fragments 1:1 with `HARD_GUARD`/`ROAD_OBJECT`;
 *   and promotes near-road `POLE` (<=3.5m) & blocking `WALL_BARRIER` (<=2.2m) to `20001+`.
 *
 * VS. OLD ONBOARD TI TLV3 TRACKER:
 *   Replaces raw unlabelled overlapping cuboids with ADAS-ready single-owner objects.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/scene/track_promoter.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.promoter`
 * ========================================================================================
 */

#include "rpc_types.h"
#include "physics/physics_preprocessor.hpp"
#include "scene/road_corridor.hpp"

#include <cstdint>

namespace rpc {

/**
 * Stage 2D: Perception Sensor Promotion & ADAS Relevance Gate (Plan #136).
 *
 * 1:1 mirror of tools/radar_perception_core/scene/track_promoter.py with zero heap allocation:
 *  - Enriches Dynamic (D*) and Static (S*) tracks with z, semantic_source, adas_zone, class_confidence_pct.
 *  - Vetoes S* static tracks overlapping confirmed WALL (>2.2m), BUILDING (>2.2m), or FOLIAGE_CURB.
 *  - Consolidates multiple S* fragments inside the same HARD_GUARD / ROAD_OBJECT 1:1.
 *  - Applies strict PARKED_VEHICLE gate (>=2.8m x >=1.2m, area >=3.5m^2, ex_snr >=3.0 dB).
 *  - Persistently promotes near-road POLE_EXEMPT (<=3.5m) & path-blocking WALL/BUILDING (<=2.2m) to 20001+.
 */
class TrackPromoter {
public:
    TrackPromoter() { reset(); }

    void reset();

    void apply(
        const RpcProfile& prof,
        const RpcTrackOutput* dyn_tracks,
        int32_t n_dyn,
        const RpcTrackOutput* stat_tracks,
        int32_t n_stat,
        const RoadCorridorBuf* corridor,
        int32_t n_points,
        const float* zr_up,
        const PointAnnotationsBuf& annotations,
        const RpcEgoState& ego,
        RpcTrackOutput* out_tracks,
        int32_t out_cap,
        int32_t& out_num_tracks
    );

private:
    struct PromotedSlot {
        int32_t tid;
        int32_t class_hint;
        double x;
        double y;
        double major_size;
        double minor_size;
        double orientation_deg;
        int32_t hits;
        int32_t misses;
        int32_t age;
    };

    PromotedSlot slots_[RPC_MAX_STRUCTURES];
    int32_t num_slots_ = 0;
    int32_t next_promoted_tid_ = RPC_PROMOTED_TID_START;

    // Pre-allocated scratch arrays (zero heap allocations)
    RpcTrackOutput enriched_dyn_[RPC_MAX_DYNAMIC_TRACKS];
    RpcTrackOutput cand_stat_[RPC_MAX_STATIC_TRACKS];
    RpcTrackOutput consolidated_stat_[RPC_MAX_STATIC_TRACKS];
    RpcTrackOutput enriched_stat_[RPC_MAX_STATIC_TRACKS];
};

}  // namespace rpc
