#pragma once

/**
 * ========================================================================================
 * Stage 2A-B: Static Obstacle CCL & World-Anchored S* Tracker (`src/grid/static_tracker.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Extracts discrete static obstacles from the DOGMa grid, maintains persistent
 *   world-anchored Static Track IDs (`S10001+`), updates residual guardrail lateral lines,
 *   and detects perpendicular zero-Doppler crossing VRUs for `S* -> D*` promotion.
 *
 * HOW IT WORKS:
 *   - Uses a zero-heap singly-linked-list reverse map (`cell_pt_head_`, `pt_next_`) instead
 *     of `std::unordered_map` so every frame runs deterministically in O(N) with zero malloc.
 *   - Runs gap-bridging CCL (`dy=2, dx=1` -> +-1.0m x +-0.5m), Two-Tier Safety Gate,
 *     persistent S* association/coasting, and slow-speed lateral VRU promotion.
 *
 * VS. OLD ONBOARD TI TLV3 TRACKER:
 *   Merges multi-meter parked cars into one stable `S10001+` box and catches `vr ~ 0`
 *   crossing pedestrians/cyclists that fall below the Doppler noise floor.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/grid/static_tracker.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.grid`
 * ========================================================================================
 */

#include "rpc_types.h"
#include "../physics/physics_preprocessor.hpp"
#include "../scene/connected_components.hpp"
#include "../scene/road_corridor.hpp"

#include <cstdint>

namespace rpc {

/** Candidate perpendicular zero-Doppler crossing VRU handed from S* -> D*. */
struct StaticPromotion {
    double x;
    double y;
    double vx_est;
    double vy_est;
};

class StaticObjectTracker {
public:
    StaticObjectTracker() { reset(); }

    void reset();

    /** Forward-warps all persistent S* centroids & VRU promotion anchors into the new sensor frame. */
    void warp_ego(double dx, double dy, double dyaw);

    /**
     * Runs gap-bridging CCL over `obstacle_cand_mask`, filters guardrails & two-tier gates,
     * updates persistent S10001+ slots, writes point ownership, and emits promotion candidates.
     */
    void update(
        const uint8_t* obstacle_cand_mask,
        float* log_odds,
        float* hits,
        const float* snr_mean,
        uint8_t* cell_class,
        const RoadCorridorBuf& corridor,
        double hard_inner_gate_m,
        const int32_t* cell_pt_head,
        const int32_t* pt_next,
        PointAnnotationsBuf& annotations,
        const RpcEgoState& ego,
        double ego_spd_mps,
        float dt_s,
        CclWorkspace& ccl_ws,
        double* left_walls,
        int32_t& n_left_walls,
        double* right_walls,
        int32_t& n_right_walls,
        RpcTrackOutput* out_static_tracks,
        int32_t& out_num_static_tracks,
        StaticPromotion* out_promotions,
        int32_t& out_num_promotions
    );

private:
    struct StaticTrackSlot {
        int32_t tid;
        double x;
        double y;
        double init_x_warped;
        double init_y_warped;
        double major_size;
        double minor_size;
        double orientation_deg;
        double excess_snr_mean;
        int32_t age;
        int32_t hits;
        int32_t misses;
        bool promoted;
    };

    struct ObsDetection {
        double x;
        double y;
        double major;
        double minor;
        double ori;
        double snr;
        int32_t pt_offset;
        int32_t pt_count;
        int32_t cell_offset;
        int32_t cell_count;
    };

    StaticTrackSlot static_tracks_[RPC_MAX_STATIC_TRACKS];
    int32_t num_static_tracks_ = 0;
    int32_t next_static_tid_ = RPC_STATIC_TID_START;

    // Flat pool backing ObsDetection point indices (zero per-frame heap allocation)
    int32_t comp_pt_pool_[RPC_MAX_POINTS];
};

}  // namespace rpc
