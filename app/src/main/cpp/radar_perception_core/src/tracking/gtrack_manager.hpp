#pragma once

/**
 * ========================================================================================
 * Stage 2B: GTRACK Point-to-Track Manager & Lifecycle (`src/tracking/gtrack_manager.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Manages the fixed 64-slot Dynamic Target Tracker (`D1..9999`) with zero heap allocation:
 *   predicts tracks via `imm_ekf`, allocates raw points directly via 3-DOF polar Mahalanobis
 *   gating BEFORE DBSCAN, rejects angle-FFT wall sidelobes via `dR/dt` vs. Doppler check,
 *   enforces Bayesian existence & physical displacement confirmation, merges duplicates,
 *   clusters unclaimed points via `polar_dbscan`, ingests `S* -> D*` VRU promotions, and
 *   prunes static overlaps via `static_arbitration`.
 *
 * VS. OLD ONBOARD TI TLV3 TRACKER:
 *   Direct point-to-track allocation retains 1-point far targets seamlessly for 15+ frames
 *   without dropping/re-spawning, while rejecting BPM/FFT sidelobe ghosts.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/tracking/gtrack_manager.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.gtrack`, `kTuning.imm`, `kTuning.dbscan`
 * ========================================================================================
 */

#include "rpc_types.h"
#include "imm_ekf.hpp"
#include "polar_dbscan.hpp"
#include "../grid/occupancy_grid.hpp"
#include "../physics/physics_preprocessor.hpp"
#include "../profile/sensor_profile.hpp"
#include "../scene/road_corridor.hpp"

#include <cstdint>

namespace rpc {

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

        // Bayesian existence log-odds & world-warped birth anchor (displacement guard)
        double log_odds_exist = 0.0;
        double birth_x_warped = 0.0;
        double birth_y_warped = 0.0;
        double max_world_disp_m = 0.0;

        // Extent, SNR & lifecycle counters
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

        // Sensor-frame Doppler vs. geometric dR/dt consistency accumulator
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

    const SensorProfile& profile_;
    DynamicSlot slots_[RPC_MAX_DYNAMIC_TRACKS];
    int32_t next_tid_ = RPC_DYNAMIC_TID_START;

    // Pre-allocated scratch buffers (zero heap allocation)
    PolarDbscanOutput dbscan_out_;
    int32_t slot_pt_head_[RPC_MAX_DYNAMIC_TRACKS];
    int32_t dyn_pt_next_[RPC_MAX_POINTS];
};

}  // namespace rpc
