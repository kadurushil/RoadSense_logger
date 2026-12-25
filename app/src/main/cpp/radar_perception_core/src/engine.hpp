#pragma once

/**
 * ========================================================================================
 * Top-Level Dual-Path Radar Perception Engine (`src/engine.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Orchestrates the complete 20 Hz pipeline with ZERO per-frame heap allocation
 *   (~1.35 MB fixed workspace per engine instance):
 *     Stage 0  (`src/ego/`)      -> Tiered Ego-Motion + Grade-Safe ZUPT Standstill Lock
 *     Stage 1  (`src/physics/`)  -> Physics Preprocessor + 6-Detector Multipath Tagger
 *     Stage 2A (`src/grid/`)     -> Double-Buffered 2D DOGMa Grid + Static S* Tracker
 *     Stage 2B (`src/tracking/`) -> Polar Mahalanobis GTRACK + 6D IMM-EKF + Polar DBSCAN
 *     Stage 2D (`src/scene/`)    -> Semantic Track Promotion & ADAS Relevance Gate
 *     Stage 2C (`src/scene/`)    -> Obstacle-Carved 20 Hz Drivable Free-Space Corridor
 *
 * VS. OLD ONBOARD TI TLV3 TRACKER:
 *   Replaces stateless single-path clustering with a dual-path Dynamic/Static world,
 *   Dynamic-First OBB carve-out, zero-overlap mutual exclusion, and semantic classes.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/engine.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.arbitration`
 * ========================================================================================
 */

#include "rpc_types.h"
#include "ego/ego_motion.hpp"
#include "grid/occupancy_grid.hpp"
#include "physics/physics_preprocessor.hpp"
#include "profile/sensor_profile.hpp"
#include "scene/road_corridor.hpp"
#include "scene/track_classifier.hpp"
#include "scene/track_promoter.hpp"
#include "tracking/gtrack_manager.hpp"

namespace rpc {

/**
 * Top-level Standalone Dual-Path Radar Perception Engine (Plan #134).
 *
 * Orchestrates Stages 0 -> 1 -> 2A -> 2A-2 -> 2B -> Mutual Exclusion with
 * zero per-frame heap allocations (~1.35 MB fixed workspace per instance).
 */
class RadarPerceptionEngine {
public:
    explicit RadarPerceptionEngine(const RpcProfile* profile = nullptr);

    void reset();

    int32_t process_frame(
        int32_t num_points,
        const float* xr,
        const float* yr,
        const float* zr,
        const float* vr,
        const float* snr_db,
        float dt_s,
        const RpcEgoHint* ego_hint,
        RpcFrameOutput* out
    );

private:
    SensorProfile profile_;
    EgoMotionEstimator ego_estimator_;
    PointPhysicsPreprocessor preprocessor_;
    StaticOccupancyGrid occupancy_grid_;
    GtrackDynamicTracker dynamic_tracker_;
    TrackPromoter track_promoter_;
    StageBTrackClassifier stage_b_classifier_;
    int32_t frame_counter_ = 0;

    // Pre-allocated per-frame scratch buffers
    float zr_up_[RPC_MAX_POINTS];
    PointAnnotationsBuf annotations_;
    RoadCorridorBuf corridor_;
    RpcTrackOutput static_tracks_[RPC_MAX_STATIC_TRACKS];
    RpcTrackOutput dynamic_tracks_[RPC_MAX_DYNAMIC_TRACKS];
    RpcTrackOutput prev_dynamic_tracks_[RPC_MAX_DYNAMIC_TRACKS];
    int32_t num_prev_dynamic_ = 0;
    StaticPromotion promotions_[RPC_MAX_STATIC_TRACKS];
};

}  // namespace rpc
