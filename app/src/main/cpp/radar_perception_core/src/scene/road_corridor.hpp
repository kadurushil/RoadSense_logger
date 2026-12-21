#pragma once

/**
 * ========================================================================================
 * Stage 2A-2b & 2C: Curved Road Corridor & Free-Space (`src/scene/road_corridor.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Builds the live curved ego road centerline, wall-bounded corridor rails, 160x120 BEV
 *   `zone_grid` (`DRIVABLE_ROAD`, `ROAD_BOUNDARY`, `BEYOND_STRUCTURE`), and Stage 2C
 *   obstacle-carved drivable free-space envelope (`x_left_free_m`, `x_right_free_m`,
 *   `drivable_length_m`, `blocked_by`).
 *
 * VS. OLD ONBOARD TI TLV3 TRACKER:
 *   Provides a 20 Hz curved drivable envelope and behind-wall zone prior that blocks
 *   mirror ghosts while opening within 3 frames at intersections/alleys.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/scene/road_corridor.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.scene`
 * ========================================================================================
 */

#include "rpc_types.h"
#include "connected_components.hpp"
#include "structure_classifier.hpp"

#include <cstdint>

namespace rpc {

/** Internal zero-allocation output container for Stage 2A-2 Road Corridor & Scene Prior. */
struct RoadCorridorBuf {
    float y_bins_m[RPC_N_Y_BINS];
    float x_center_m[RPC_N_Y_BINS];
    float x_left_wall_m[RPC_N_Y_BINS];
    float x_right_wall_m[RPC_N_Y_BINS];
    float x_left_free_m[RPC_N_Y_BINS];
    float x_right_free_m[RPC_N_Y_BINS];
    float drivable_length_m = 30.0f;
    int32_t blocked_by = RPC_BLOCKED_OPEN;
    uint8_t left_solid_mask[RPC_N_Y_BINS];
    uint8_t right_solid_mask[RPC_N_Y_BINS];
    uint8_t zone_grid[RPC_GRID_CELLS];
    RpcSceneStructure structures[RPC_MAX_STRUCTURES];
    int32_t num_structures = 0;
};

/**
 * Stage 2A-2b: Dynamic Road Corridor Ray-Cast, 2D Zone Grid & 50ms Warped Prior.
 * 1:1 mirror of tools/radar_perception_core/scene/road_corridor.py.
 */
class SceneStructureAnalyzer {
public:
    static constexpr double kHardInnerGateM = StructureClassifier::kHardInnerGateM;

    SceneStructureAnalyzer() { reset(); }

    void reset();

    /** Returns pointer to previous frame's zone_grid warped into current sensor frame. */
    const uint8_t* get_warped_zone_grid(const RpcEgoState& ego);

    /**
     * Classifies structures out of `obstacle_cand_mask` (mutates mask in-place to remove walls/buildings),
     * updates `cell_class`, fills `corridor`, and outputs scalar left/right wall summaries.
     */
    void analyze(
        uint8_t* obstacle_cand_mask,
        const float* log_odds,
        const float* hits,
        const float* snr_mean,
        const float* snr_var,
        uint8_t* cell_class,
        const RpcEgoState& ego,
        CclWorkspace& ccl_ws,
        RoadCorridorBuf& corridor,
        double* out_left_walls,
        int32_t& out_num_left_walls,
        double* out_right_walls,
        int32_t& out_num_right_walls
    );

    /**
     * Stage 2C: Refines corridor in-place with obstacle-carved & horizon-limited drivable
     * free-space envelope (1:1 mirror of Python road_corridor.py:compute_drivable_freespace).
     */
    void compute_drivable_freespace(
        RoadCorridorBuf& corridor,
        const RpcTrackOutput* tracks,
        int32_t num_tracks,
        const float* log_odds,
        const float* hits,
        const uint8_t* cell_class,
        int32_t num_points,
        const float* xr,
        const float* yr,
        const RpcEgoState& ego
    );

private:
    StructureClassifier classifier_;
    double kappa_ema_ = 0.0;
    double left_width_ema_ = 5.0;
    double right_width_ema_ = 5.0;
    double drivable_len_smooth_ = 30.0;
    float x_left_smooth_[RPC_N_Y_BINS];
    float x_right_smooth_[RPC_N_Y_BINS];
    int32_t left_miss_cnt_[RPC_N_Y_BINS];
    int32_t right_miss_cnt_[RPC_N_Y_BINS];

    uint8_t last_zone_grid_[RPC_GRID_CELLS];
    uint8_t warped_zone_grid_[RPC_GRID_CELLS];
    uint8_t wall_mask_[RPC_GRID_CELLS];
    uint8_t bldg_mask_[RPC_GRID_CELLS];
    uint8_t foliage_curb_mask_[RPC_GRID_CELLS];
};

}  // namespace rpc
