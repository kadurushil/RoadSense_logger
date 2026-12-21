#pragma once

/**
 * ========================================================================================
 * Stage 2A: Ego-Compensated 2D DOGMa Static Occupancy Grid (`src/grid/occupancy_grid.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Maintains the scrolling double-buffered 2D evidential occupancy grid (120 x 160 cells
 *   @ 0.5 m = 19,200 cells, 7 float32 channels = ~1.08 MB) with zero per-frame malloc.
 *
 * HOW IT WORKS:
 *   1. Double-buffered inverse rigid-body warp (`grid_buf_[2][7][19200]`) skipped entirely
 *      when ZUPT-locked at standstill (0.00 m drift!).
 *   2. Dynamic-First OBB carve-out & point claiming prevents moving trucks from leaving S* wakes.
 *   3. Free-space ray carving + SNR-weighted log-odds + Z-trust + micro-Doppler cell stats.
 *   4. Semantic masks (`OVERHEAD_SIGN`, `FOLIAGE`, `OBJECT`).
 *   5. Delegates 5-class scene classification to `SceneStructureAnalyzer` and persistent
 *      `S10001+` tracking / VRU promotion to `StaticObjectTracker`.
 *
 * VS. OLD ONBOARD TI TLV3 TRACKER:
 *   Adds persistent static world memory, suppresses overhead gantries & fluttering foliage,
 *   and eliminates traffic-light drift.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/grid/occupancy_grid.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.grid`
 * ========================================================================================
 */

#include "rpc_types.h"
#include "static_tracker.hpp"
#include "../physics/physics_preprocessor.hpp"
#include "../profile/sensor_profile.hpp"
#include "../scene/connected_components.hpp"
#include "../scene/road_corridor.hpp"

#include <cstdint>

namespace rpc {

/** Predicted moving D* oriented footprint used to carve stale static evidence in DOGMa. */
struct DynamicFootprint {
    float x;
    float y;
    float major_size;
    float minor_size;
    float orientation_deg;
};

class StaticOccupancyGrid {
public:
    static constexpr int kChannels = 7;
    enum Channel : int {
        kLogOdds = 0,     // Evidential log-odds occupancy [-3..+8]
        kHits = 1,        // Decayed static observation count [0..50]
        kSnrMean = 2,     // EMA of Excess SNR (dB)
        kSnrVar = 3,      // EMA of Excess SNR variance (speckle detector for foliage)
        kZWSum = 4,       // Accumulated inverse-variance Z trust weight
        kZValSum = 5,     // Weighted sum of upward-positive Z (m)
        kMicroDopSq = 6   // EMA of world_vr^2 (micro-Doppler leaf-flutter detector)
    };

    explicit StaticOccupancyGrid(const SensorProfile& profile);

    void reset();

    /** Returns 1-cell dilated mature static mask (size RPC_GRID_CELLS) for Stage 1 gating. */
    const uint8_t* get_mature_static_mask();

    /** Returns previous frame's 160x120 structural zone grid warped into current sensor frame. */
    const uint8_t* get_warped_zone_grid(const RpcEgoState& ego);

    float left_guardrail_x() const { return left_guardrail_x_; }
    float right_guardrail_x() const { return right_guardrail_x_; }
    const float* raw_log_odds() const { return grid_buf_[cur_buf_][kLogOdds]; }
    const float* raw_hits() const { return grid_buf_[cur_buf_][kHits]; }
    const uint8_t* raw_cell_class() const { return cell_class_; }

    /** Delegates Stage 2C obstacle-carved drivable free-space envelope to SceneStructureAnalyzer. */
    void compute_drivable_freespace(
        RoadCorridorBuf& corridor,
        const RpcTrackOutput* tracks,
        int32_t num_tracks,
        int32_t num_points,
        const float* xr,
        const float* yr,
        const RpcEgoState& ego
    ) {
        structure_analyzer_.compute_drivable_freespace(
            corridor, tracks, num_tracks,
            raw_log_odds(), raw_hits(), raw_cell_class(),
            num_points, xr, yr, ego
        );
    }

    /** Executes one full Stage 2A + 2A-2 cycle. */
    void update(
        int32_t num_points,
        const float* xr,
        const float* yr,
        const float* zr_up,
        PointAnnotationsBuf& annotations,
        const RpcEgoState& ego,
        float dt_s,
        RoadCorridorBuf& out_corridor,
        RpcTrackOutput* out_static_tracks,
        int32_t& out_num_static_tracks,
        StaticPromotion* out_promotions,
        int32_t& out_num_promotions,
        bool build_snapshot,
        float* out_occ_prob,
        uint8_t* out_cell_class,
        const DynamicFootprint* dyn_footprints = nullptr,
        int32_t num_dyn_footprints = 0
    );

private:
    void warp_grid(double dx, double dy, double dyaw);

    const SensorProfile& profile_;
    SceneStructureAnalyzer structure_analyzer_;
    StaticObjectTracker static_tracker_;
    CclWorkspace ccl_ws_;

    // Double-buffered Structure-of-Arrays (SoA) 7 x 19,200 float32 grid (~1.08 MB total)
    float grid_buf_[2][kChannels][RPC_GRID_CELLS];
    int cur_buf_ = 0;

    uint8_t cell_class_[RPC_GRID_CELLS];
    uint8_t mature_mask_[RPC_GRID_CELLS];
    uint8_t obstacle_cand_mask_[RPC_GRID_CELLS];

    // Sparse cell -> point reverse singly-linked list (O(1) insert, O(active_cells) clear)
    int32_t cell_pt_head_[RPC_GRID_CELLS];
    int32_t pt_next_[RPC_MAX_POINTS];
    int32_t active_cells_[RPC_MAX_POINTS];
    int32_t num_active_cells_ = 0;

    float left_guardrail_x_ = 0.0f;
    float right_guardrail_x_ = 0.0f;
};

}  // namespace rpc
