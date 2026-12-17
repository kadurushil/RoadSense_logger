#pragma once

#include "rpc_types.h"
#include "imm_ekf.hpp"
#include "polar_dbscan.hpp"
#include "../grid/occupancy_grid.hpp"
#include "../physics/physics_preprocessor.hpp"
#include "../profile/sensor_profile.hpp"
#include "../scene/road_corridor.hpp"

#include <cstdint>

namespace rpc {

/**
 * Stage 2B-3: Fixed-Pool GTRACK Point-to-Track Allocator, Lifecycle & Birth Manager.
 * 1:1 mirror of tools/radar_perception_core/gtrack_dynamic_tracker.py.
 */
class GtrackDynamicTracker {
public:
    explicit GtrackDynamicTracker(const SensorProfile& profile);

    void reset();

    void update(
        int32_t num_points,
        const float* xr,
        const float* yr,
        const float* vr,
        const float* snr_db,
        PointAnnotationsBuf& annotations,
        const RpcEgoState& ego,
        float dt_s,
        const StaticPromotion* promotions,
        int32_t num_promotions,
        const RoadCorridorBuf* road_corridor,
        RpcTrackOutput* out_dynamic_tracks,
        int32_t& out_num_dynamic_tracks,
        const RpcTrackOutput* static_tracks = nullptr,
        int32_t num_static_tracks = 0,
        const float* occ_log_odds = nullptr,
        const float* occ_hits = nullptr,
        const uint8_t* occ_cell_class = nullptr
    );

private:
    struct DynamicSlot {
        bool active = false;
        int32_t tid = 0;
        int32_t state = RPC_TRACK_STATE_TENTATIVE;
        ImmEkfState imm;

        double log_odds_exist = 0.0;
        double birth_x_warped = 0.0;
        double birth_y_warped = 0.0;
        double max_world_disp_m = 0.0;

        double major_size = 1.6;
        double minor_size = 1.2;
        double orientation_deg = 0.0;
        double excess_snr_ema = 0.0;
        int32_t age = 0;
        int32_t hits = 0;
        int32_t misses = 0;
        int32_t last_num_pts = 0;
        bool is_promoted_crossing = false;
        int32_t stationary_streak = 0;
        int32_t promoted_no_dyn_streak = 0;

        double prev_meas_r = -1.0;
        double prev_meas_vr = 0.0;
        int32_t steps_since_hit = 0;
        double cum_dr_meas = 0.0;
        double cum_dr_dop = 0.0;
        double dop_cons_dur_s = 0.0;
    };

    DynamicSlot* spawn_track(
        double px,
        double py,
        double vx,
        double vy,
        double major,
        double minor,
        double excess_snr,
        int32_t num_pts,
        bool from_promotion,
        double vr_birth
    );

    static int32_t classify_static_overlap(
        double px,
        double py,
        const RoadCorridorBuf* road_corridor,
        const RpcTrackOutput* static_tracks,
        int32_t num_static_tracks,
        const float* occ_log_odds,
        const float* occ_hits,
        const uint8_t* occ_cell_class
    );

    const SensorProfile& profile_;
    DynamicSlot slots_[RPC_MAX_DYNAMIC_TRACKS];
    int32_t next_tid_ = RPC_DYNAMIC_TID_START;

    // Pre-allocated scratch for point allocation & Polar DBSCAN
    PolarDbscanOutput dbscan_out_;
    int32_t slot_pt_head_[RPC_MAX_DYNAMIC_TRACKS];
    int32_t dyn_pt_next_[RPC_MAX_POINTS];
};

}  // namespace rpc
