#pragma once

/**
 * ========================================================================================
 * Stage B: Zero-Heap Vision-Supervised Track Classifier & Noise Gate (`track_classifier.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Runs the exact pre-Z-FIX Vision-trained Two-Head Shallow Depth-4 GBDT compiled into
 *   `track_classifier_weights.hpp` with ZERO per-frame heap allocation (< 20 us/frame):
 *     - Head 1: Causal EMA-smoothed `P_real` conservative dynamic noise veto
 *               (with hard IN_PATH / HARD_GUARD physical safety immunity).
 *     - Head 2: 4-class dynamic semantic upgrade (`CAR`, `TRUCK_BUS`, `TWO_WHEELER`,
 *               `PEDESTRIAN`) + calibrated `class_confidence_pct` & `p_real_pct`.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/scene/track_classifier.py`
 * ========================================================================================
 */

#include "rpc_types.h"
#include "../physics/physics_preprocessor.hpp"
#include "road_corridor.hpp"

#include <cstdint>

namespace rpc {

class StageBTrackClassifier {
public:
    static constexpr int32_t kMaxSlots = 128;
    static constexpr int32_t kHistLen = 12;
    static constexpr int32_t kBgWinLen = 200;

    StageBTrackClassifier();
    void reset();

    /**
     * Scores all confirmed/coasted tracks in `tracks[0..num_tracks-1]`, applies
     * conservative dynamic noise veto when `mode == RPC_STAGE_B_ACTIVE`, and updates
     * `class_hint`, `class_confidence_pct`, and `p_real_pct` in-place.
     */
    void apply(
        int32_t mode,
        int32_t frame_idx,
        float dt_s,
        int32_t num_points,
        const float* xr,
        const float* yr,
        const float* zr_up,
        const float* vr,
        const float* snr_db,
        const PointAnnotationsBuf& ann,
        const RpcEgoState& ego,
        const float* occ_log_odds,
        const RoadCorridorBuf& corridor,
        RpcTrackOutput* tracks,
        int32_t& num_tracks
    );

private:
    struct TrackSlot {
        bool active = false;
        int32_t tid = 0;
        int32_t last_seen_frame = 0;
        int32_t obs_count = 0;

        double birth_x_w = 0.0;
        double birth_y_w = 0.0;
        double prev_x = 0.0;
        double prev_y = 0.0;
        double prev_vx = 0.0;
        double prev_vy = 0.0;
        double prev_r = 0.0;
        double cum_path_len_m = 0.0;
        double cum_dr_meas_m = 0.0;
        double cum_dr_dop_m = 0.0;
        double cum_dt_s = 0.0;
        double pred_err_ema_m = 0.0;
        int32_t max_pts = 0;

        float snr_ring[kHistLen] = {};
        float pts_ring[kHistLen] = {};
        float wspd_ring[kHistLen] = {};
        int32_t ring_head = 0;
        int32_t ring_len = 0;

        double ema_logit_real = 0.0;
        double ema_cls_logits[4] = {0.0, 0.0, 0.0, 0.0};
    };

    TrackSlot slots_[kMaxSlots];
    float bg_ring_[kBgWinLen] = {};
    int32_t bg_head_ = 0;
    int32_t bg_len_ = 0;
    double bg_snr_ref_ = 0.0;

    void warp_slots(const RpcEgoState& ego);
    TrackSlot* find_or_alloc_slot(int32_t tid, int32_t frame_idx);
    static double eval_h1_trees(const double* fv);
    static double eval_h2_class_trees(int32_t cls_k, const double* fv);
};

}  // namespace rpc
