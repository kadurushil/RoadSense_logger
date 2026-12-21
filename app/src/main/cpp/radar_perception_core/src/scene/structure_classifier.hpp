#pragma once

/**
 * ========================================================================================
 * Stage 2A-2a: 5-Class DOGMa Scene Classifier (`src/scene/structure_classifier.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Segments static DOGMa occupancy cells into strictly disjoint single-owner masks:
 *   `BUILDING`, `WALL`, `FOLIAGE_CURB`, `POLE_EXEMPT`, and `HARD_GUARD` / `ROAD_OBJECT`,
 *   with ego-warped persistent structure IDs (`B1..`, `W1..`, `F1..`).
 *
 * HOW IT WORKS:
 *   1. Step 2A: Isotropic CCL + PCA + crossing-pedestrian wake guard.
 *   2. Step 2B: Column-band walls + building corner shadow absorption.
 *   3. Step 2C: Range-adaptive deterministic `POLE_EXEMPT` rescue (compactness, wide-body
 *      car-corner veto, and local wall SNR contrast check).
 *   4. Step 2C-2: Dedicated `FOLIAGE_CURB` pass (`hits <= 3.1` safety cap).
 *   5. Step 2D: Parallel-wall NMS merge, persistent IDs & OBB priority deduplication.
 *
 * VS. OLD ONBOARD TI TLV3 TRACKER:
 *   Legacy tracker could not distinguish walls, buildings, foliage, or poles — roadside
 *   clutter bled into lanes and spawned flickering boxes.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/scene/structure_classifier.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.scene`
 * ========================================================================================
 */

#include "rpc_types.h"
#include "connected_components.hpp"

#include <cstdint>

namespace rpc {

/**
 * Stage 2A-2a: Disjoint Architectural Structure Classifier (Plan #132B & #132C Part 1).
 *
 * Separates occupied obstacle candidates into strictly non-overlapping masks:
 *   - BUILDING (bldg_mask)
 *   - WALL (wall_mask)
 *   - POLE_EXEMPT (isolated high-contrast bright metallic poles rescued from wall_mask)
 *   - HARD_GUARD / ROAD_OBJECT (road_obj_mask)
 * and maintains ego-warped persistent structure IDs (B1.., W1..).
 */
class StructureClassifier {
public:
    static constexpr double kHardInnerGateM = 2.2;

    StructureClassifier() { reset(); }

    void reset();

    void classify(
        const uint8_t* obstacle_cand_mask,
        const float* log_odds,
        const float* hits,
        const float* snr_mean,
        const float* snr_var,
        const uint8_t* foliage_mask,
        const RpcEgoState& ego,
        double kappa_ema,
        CclWorkspace& ccl_ws,
        uint8_t* cell_class,
        uint8_t* out_wall_mask,
        uint8_t* out_bldg_mask,
        uint8_t* out_foliage_curb_mask,
        RpcSceneStructure* out_structs,
        int32_t& out_num_structs,
        double* out_left_walls,
        int32_t& out_num_left_walls,
        double* out_right_walls,
        int32_t& out_num_right_walls
    );

private:
    struct PrevStructSlot {
        int32_t label;
        int32_t sid_num;
        double cx_m;
        double cy_m;
    };

    PrevStructSlot prev_structs_[RPC_MAX_STRUCTURES];
    int32_t num_prev_structs_ = 0;
    int32_t next_wall_id_ = 1;
    int32_t next_bldg_id_ = 1;
    int32_t next_foliage_id_ = 1;

    // Pre-allocated scratch masks (zero per-frame malloc)
    uint8_t non_bldg_cand_[RPC_GRID_CELLS];
    uint8_t rem_outer_[RPC_GRID_CELLS];
    uint8_t base_pole_cand_[RPC_GRID_CELLS];
    uint8_t bright_pole_exempt_[RPC_GRID_CELLS];
    uint8_t foliage_cand_[RPC_GRID_CELLS];
    uint8_t road_obj_mask_[RPC_GRID_CELLS];

    // Wall-fragment merging scratch buffers
    int32_t merged_cells_[RPC_GRID_CELLS];
    int32_t merged_offset_[kMaxCclComponents];
    int32_t merged_size_[kMaxCclComponents];
    int32_t merged_y0_[kMaxCclComponents];
    int32_t merged_y1_[kMaxCclComponents];
    double merged_xsum_[kMaxCclComponents];
};

}  // namespace rpc
