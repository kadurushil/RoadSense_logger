#pragma once

#include "rpc_types.h"
#include "../physics/physics_preprocessor.hpp"
#include "../profile/sensor_profile.hpp"
#include "../scene/connected_components.hpp"
#include "../scene/road_corridor.hpp"

#include <cstdint>

namespace rpc {

struct StaticPromotion {
    double x;
    double y;
    double vx_est;
    double vy_est;
};

struct DynamicFootprint {
    float x;
    float y;
    float major_size;
    float minor_size;
    float orientation_deg;
};

/**
 * Stage 2A: Ego-Compensated 2D Evidential Occupancy Grid & World-Anchored Static Objects.
 * 1:1 mirror of tools/radar_perception_core/occupancy_grid.py.
 *
 * Double-buffered SoA layout (7 channels x 19,200 float32 = ~1.08 MB + masks) with zero per-frame
 * dynamic allocation.
 */
class StaticOccupancyGrid {
public:
    static constexpr int kChannels = 7;
    enum Channel : int {
        kLogOdds = 0,
        kHits = 1,
        kSnrMean = 2,
        kSnrVar = 3,
        kZWSum = 4,
        kZValSum = 5,
        kMicroDopSq = 6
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

    /**
     * Updates the 2D static occupancy grid, extracts world-anchored Static Tracks (IDs 10001+),
     * updates RoadCorridorBuf, and emits cross-cell motion promotion candidates.
     */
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

    void warp_grid(double dx, double dy, double dyaw);

    const SensorProfile& profile_;
    SceneStructureAnalyzer structure_analyzer_;
    CclWorkspace ccl_ws_;

    // Double-buffered 7 x 19,200 float32 grid (~1.08 MB total)
    float grid_buf_[2][kChannels][RPC_GRID_CELLS];
    int cur_buf_ = 0;

    uint8_t cell_class_[RPC_GRID_CELLS];
    uint8_t mature_mask_[RPC_GRID_CELLS];
    uint8_t obstacle_cand_mask_[RPC_GRID_CELLS];

    // Static point -> cell reverse linked list (zero malloc replacement for Python dict)
    int32_t cell_pt_head_[RPC_GRID_CELLS];
    int32_t pt_next_[RPC_MAX_POINTS];
    int32_t comp_pt_pool_[RPC_MAX_POINTS];
    int32_t active_cells_[RPC_MAX_POINTS];
    int32_t num_active_cells_ = 0;

    StaticTrackSlot static_tracks_[RPC_MAX_STATIC_TRACKS];
    int32_t num_static_tracks_ = 0;
    int32_t next_static_tid_ = RPC_STATIC_TID_START;

    float left_guardrail_x_ = 0.0f;
    float right_guardrail_x_ = 0.0f;
};

}  // namespace rpc
