/**
 * ========================================================================================
 * Top-Level Perception Pipeline Orchestrator Impl (`src/engine.cpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Wires all 5 radar perception stages together for one 20 Hz frame inside a single
 *   zero-per-frame-heap-allocation `RadarPerceptionEngine` instance (~1.35 MB fixed state).
 *
 * HOW IT WORKS (per-frame execution order):
 *   - Stage 0:    `ego_estimator_.update()` -> tiered CAN/IMU/RANSAC ego velocity & ZUPT.
 *   - Sign fix:   Applies `z_sign` so TI DSP inverted elevation becomes +Z up.
 *   - Stage 1:    `preprocessor_.process()` -> Excess SNR, `world_vr`, FFT veto & multipath tags.
 *   - Stage 2A:   Builds predicted dynamic OBB footprints from previous frame for carve-out,
 *                 then runs `occupancy_grid_.update()` (DOGMa grid + Scene + S10001+ + VRU seeds).
 *   - Stage 2B:   `dynamic_tracker_.update()` (GTRACK alloc, IMM-EKF, Polar DBSCAN, arbitration).
 *   - Part A OBB: Suppresses static tracks & `ROAD_OBJECT`/`HARD_GUARD` overlapping moving D1.. OBBs.
 *   - Stage 2D:   `track_promoter_.apply()` (semantic enrichment, ADAS zones, P20001+ promotion).
 *   - Stage 2C:   `compute_drivable_freespace()` (obstacle-carved 60-bin corridor).
 *
 * PYTHON MIRROR: `tools/radar_perception_core/engine.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.arbitration`
 * ========================================================================================
 */

#include "engine.hpp"
#include "tuning_params.hpp"
#include "math/scalar_utils.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstring>

namespace rpc {

RadarPerceptionEngine::RadarPerceptionEngine(const RpcProfile* profile)
    : profile_(profile),
      ego_estimator_(profile_),
      preprocessor_(profile_),
      occupancy_grid_(profile_),
      dynamic_tracker_(profile_) {}

/** Resets every stateful subsystem (ego EMA, DOGMa grid, tracks, promoter, cached D1.. list). */
void RadarPerceptionEngine::reset() {
    ego_estimator_.reset();
    occupancy_grid_.reset();
    dynamic_tracker_.reset();
    track_promoter_.reset();
    stage_b_classifier_.reset();
    frame_counter_ = 0;
    num_prev_dynamic_ = 0;
}

/**
 * Executes the complete 5-stage pipeline on one TLV1 point cloud frame.
 * Returns 0 on success, -1 if `out` is null, -2 if `num_points < 0`, -3 if input arrays are null.
 */
int32_t RadarPerceptionEngine::process_frame(
    int32_t num_points,
    const float* xr,
    const float* yr,
    const float* zr,
    const float* vr,
    const float* snr_db,
    float dt_s,
    const RpcEgoHint* ego_hint,
    RpcFrameOutput* out
) {
    if (out == nullptr) return -1;
    if (num_points < 0) return -2;
    if (num_points > 0 && (xr == nullptr || yr == nullptr || zr == nullptr || vr == nullptr || snr_db == nullptr)) {
        return -3;
    }

    const auto t0 = std::chrono::steady_clock::now();
    const int32_t n = std::min<int32_t>(num_points, RPC_MAX_POINTS);

    // Stage 0: Tiered Ego-Motion & ZUPT Lock
    const RpcEgoState ego = ego_estimator_.update(n, xr, yr, vr, dt_s, ego_hint);

    // Normalize TI DSP elevation sign (dss_data_path.c outputs -sin(el))
    const float z_sign = profile_.raw().z_sign;
    for (int32_t i = 0; i < n; ++i) {
        zr_up_[i] = zr[i] * z_sign;
    }

    // Stage 1: Physics Preprocessor & Non-Destructive Geometric Multipath Tagger
    const uint8_t* static_prior = occupancy_grid_.get_mature_static_mask();
    const uint8_t* zone_prior = occupancy_grid_.get_warped_zone_grid(ego);
    preprocessor_.process(
        n, xr, yr, zr_up_, vr, snr_db, ego,
        occupancy_grid_.left_guardrail_x(),
        occupancy_grid_.right_guardrail_x(),
        static_prior, zone_prior,
        annotations_
    );

    // Build predicted moving D* OBB footprints from previous frame for Dynamic-First DOGMa carve-out
    const EngineArbitrationTuning& arb = kTuning.arbitration;
    const float dt_clamped = clamp_f(dt_s, 0.005f, 0.25f);
    DynamicFootprint dyn_fps[RPC_MAX_DYNAMIC_TRACKS];
    int32_t num_dyn_fps = 0;
    for (int32_t i = 0; i < num_prev_dynamic_; ++i) {
        const RpcTrackOutput& d = prev_dynamic_tracks_[i];
        if ((d.state == RPC_TRACK_STATE_CONFIRMED || d.state == RPC_TRACK_STATE_COASTED) && d.hits >= arb.min_dyn_hits) {
            const double wspd = std::hypot(
                static_cast<double>(d.vx) + static_cast<double>(ego.vx_right_mps),
                static_cast<double>(d.vy) + static_cast<double>(ego.vy_fwd_mps)
            );
            const double min_w = (d.class_hint == RPC_CLASS_VRU && d.major_size < arb.vru_max_major_m)
                                     ? arb.min_wspd_vru_mps
                                     : arb.min_wspd_vehicle_mps;
            if (wspd >= min_w) {
                dyn_fps[num_dyn_fps++] = DynamicFootprint{
                    d.x + d.vx * dt_clamped,
                    d.y + d.vy * dt_clamped,
                    d.major_size,
                    d.minor_size,
                    d.orientation_deg
                };
            }
        }
    }

    // Stage 2A & 2A-2: 2D Static Occupancy Grid + Structural Road Corridor
    int32_t n_static = 0;
    int32_t n_promotions = 0;
    const bool want_snap = (out->build_grid_snapshot != 0);
    occupancy_grid_.update(
        n, xr, yr, zr_up_, annotations_, ego, dt_s,
        corridor_, static_tracks_, n_static,
        promotions_, n_promotions,
        want_snap, out->out_occ_prob, out->out_cell_class,
        dyn_fps, num_dyn_fps
    );

    // Stage 2B: GTRACK Point-to-Track Allocation + 2-Model IMM-EKF + Polar DBSCAN + DOGMa Static Veto
    int32_t n_dynamic = 0;
    dynamic_tracker_.update(
        n, xr, yr, vr, snr_db, annotations_, ego, dt_s,
        promotions_, n_promotions, &corridor_,
        dynamic_tracks_, n_dynamic,
        static_tracks_, n_static,
        occupancy_grid_.raw_log_odds(),
        occupancy_grid_.raw_hits(),
        occupancy_grid_.raw_cell_class()
    );
    num_prev_dynamic_ = n_dynamic;
    if (n_dynamic > 0) {
        std::memcpy(prev_dynamic_tracks_, dynamic_tracks_, static_cast<size_t>(n_dynamic) * sizeof(RpcTrackOutput));
    }

    // Part A Full Oriented-Box (OBB) Cross-Path Mutual Exclusion:
    // Suppress any S* static track OR ROAD_OBJECT/HARD_GUARD structure overlapping a confirmed/coasted
    // genuinely moving D* track's full oriented footprint.
    int32_t active_dyn_idx[RPC_MAX_DYNAMIC_TRACKS];
    int32_t n_active_dyn = 0;
    for (int32_t i = 0; i < n_dynamic; ++i) {
        const RpcTrackOutput& d = dynamic_tracks_[i];
        if ((d.state == RPC_TRACK_STATE_CONFIRMED || d.state == RPC_TRACK_STATE_COASTED) && d.hits >= arb.min_dyn_hits) {
            const double wspd = std::hypot(
                static_cast<double>(d.vx) + static_cast<double>(ego.vx_right_mps),
                static_cast<double>(d.vy) + static_cast<double>(ego.vy_fwd_mps)
            );
            const double min_w = (d.class_hint == RPC_CLASS_VRU && d.major_size < arb.vru_max_major_m)
                                     ? arb.min_wspd_vru_mps
                                     : arb.min_wspd_vehicle_mps;
            if (wspd >= min_w) {
                active_dyn_idx[n_active_dyn++] = i;
            }
        }
    }

    auto overlaps_dyn_obb = [&](double px, double py, double extra_pad) -> bool {
        for (int32_t m = 0; m < n_active_dyn; ++m) {
            const RpcTrackOutput& d = dynamic_tracks_[active_dyn_idx[m]];
            const double hdg = static_cast<double>(d.orientation_deg) * kDegToRad;
            const double ux_h = std::sin(hdg);
            const double uy_h = std::cos(hdg);
            const double dx = px - static_cast<double>(d.x);
            const double dy = py - static_cast<double>(d.y);
            const double hl = 0.5 * std::max(static_cast<double>(d.major_size), 1.4) + extra_pad;
            const double hw = 0.5 * std::max(static_cast<double>(d.minor_size), 1.0) + extra_pad;
            if (std::fabs(dx * ux_h + dy * uy_h) <= hl && std::fabs(dx * uy_h - dy * ux_h) <= hw) {
                return true;
            }
        }
        return false;
    };

    // Populate caller output buffers
    out->ego_state = ego;
    out->left_guardrail_x = occupancy_grid_.left_guardrail_x();
    out->right_guardrail_x = occupancy_grid_.right_guardrail_x();

    if (n > 0) {
        const size_t fbytes = static_cast<size_t>(n) * sizeof(float);
        const size_t bbytes = static_cast<size_t>(n) * sizeof(uint8_t);
        const size_t ibytes = static_cast<size_t>(n) * sizeof(int32_t);
        if (out->out_range_m) std::memcpy(out->out_range_m, annotations_.range_m, fbytes);
        if (out->out_azimuth_rad) std::memcpy(out->out_azimuth_rad, annotations_.azimuth_rad, fbytes);
        if (out->out_world_vr_mps) std::memcpy(out->out_world_vr_mps, annotations_.world_vr_mps, fbytes);
        if (out->out_excess_snr_db) std::memcpy(out->out_excess_snr_db, annotations_.excess_snr_db, fbytes);
        if (out->out_z_trust_weight) std::memcpy(out->out_z_trust_weight, annotations_.z_trust_weight, fbytes);
        if (out->out_motion_class) std::memcpy(out->out_motion_class, annotations_.motion_class, bbytes);
        if (out->out_multipath_flag) std::memcpy(out->out_multipath_flag, annotations_.multipath_flag, bbytes);
        if (out->out_assigned_track_id) std::memcpy(out->out_assigned_track_id, annotations_.assigned_track_id, ibytes);
        if (out->out_clutter_hint) std::memcpy(out->out_clutter_hint, annotations_.clutter_hint, bbytes);
        if (out->out_scene_zone) std::memcpy(out->out_scene_zone, annotations_.scene_zone, bbytes);
    }

    // Filter static tracks and ROAD_OBJECT/HARD_GUARD structures overlapping active moving D* OBB
    RpcTrackOutput filtered_stat[RPC_MAX_STATIC_TRACKS];
    int32_t n_filtered_stat = 0;
    for (int32_t i = 0; i < n_static; ++i) {
        const RpcTrackOutput& st = static_tracks_[i];
        const double st_pad = arb.static_overlap_pad_m + 0.5 * std::min(static_cast<double>(st.minor_size), arb.static_overlap_minor_cap_m);
        if (n_active_dyn == 0 || !overlaps_dyn_obb(static_cast<double>(st.x), static_cast<double>(st.y), st_pad)) {
            filtered_stat[n_filtered_stat++] = st;
        }
    }
    if (n_active_dyn > 0 && corridor_.num_structures > 0) {
        int32_t kept_s = 0;
        for (int32_t i = 0; i < corridor_.num_structures; ++i) {
            const RpcSceneStructure& s = corridor_.structures[i];
            if ((s.label == RPC_STRUCT_ROAD_OBJECT || s.label == RPC_STRUCT_HARD_GUARD) &&
                overlaps_dyn_obb(static_cast<double>(s.cx_m), static_cast<double>(s.cy_m), arb.struct_overlap_pad_m)) {
                continue;
            }
            corridor_.structures[kept_s++] = s;
        }
        corridor_.num_structures = kept_s;
    }

    int32_t out_t = 0;
    const int32_t cap_t = (out->out_tracks != nullptr) ? out->tracks_capacity : 0;
    if (profile_.raw().enable_semantic_promotion != 0) {
        track_promoter_.apply(
            profile_.raw(),
            dynamic_tracks_,
            n_dynamic,
            filtered_stat,
            n_filtered_stat,
            &corridor_,
            n,
            zr_up_,
            annotations_,
            ego,
            out->out_tracks,
            cap_t,
            out_t
        );
    } else {
        for (int32_t i = 0; i < n_dynamic && out_t < cap_t; ++i) {
            out->out_tracks[out_t++] = dynamic_tracks_[i];
        }
        for (int32_t i = 0; i < n_filtered_stat && out_t < cap_t; ++i) {
            out->out_tracks[out_t++] = filtered_stat[i];
        }
    }
    // Stage B: Vision-Supervised Probabilistic Noise Gate + 4-Class Dynamic Semantic Upgrade (Plan #138)
    stage_b_classifier_.apply(
        profile_.raw().stage_b_mode,
        frame_counter_,
        dt_s,
        n,
        xr,
        yr,
        zr_up_,
        vr,
        snr_db,
        annotations_,
        ego,
        occupancy_grid_.raw_log_odds(),
        corridor_,
        out->out_tracks,
        out_t
    );
    frame_counter_++;
    out->num_tracks = out_t;

    // Stage 2C: Refine 20 Hz Drivable Free-Space Corridor Length & Shoulder Carving
    occupancy_grid_.compute_drivable_freespace(
        corridor_,
        out->out_tracks,
        out_t,
        n,
        xr,
        yr,
        ego
    );

    int32_t n_struct_out = 0;
    const int32_t cap_s = (out->out_structures != nullptr) ? out->structures_capacity : 0;
    for (int32_t i = 0; i < corridor_.num_structures && n_struct_out < cap_s; ++i) {
        const RpcSceneStructure& s = corridor_.structures[i];
        if (n_active_dyn > 0 &&
            (s.label == RPC_STRUCT_ROAD_OBJECT || s.label == RPC_STRUCT_HARD_GUARD) &&
            overlaps_dyn_obb(static_cast<double>(s.cx_m), static_cast<double>(s.cy_m), arb.struct_overlap_pad_m)) {
            continue;
        }
        out->out_structures[n_struct_out++] = s;
    }
    out->num_structures = n_struct_out;

    if (out->out_y_bins_m) std::memcpy(out->out_y_bins_m, corridor_.y_bins_m, RPC_N_Y_BINS * sizeof(float));
    if (out->out_x_center_m) std::memcpy(out->out_x_center_m, corridor_.x_center_m, RPC_N_Y_BINS * sizeof(float));
    if (out->out_x_left_wall_m) std::memcpy(out->out_x_left_wall_m, corridor_.x_left_wall_m, RPC_N_Y_BINS * sizeof(float));
    if (out->out_x_right_wall_m) std::memcpy(out->out_x_right_wall_m, corridor_.x_right_wall_m, RPC_N_Y_BINS * sizeof(float));
    if (out->out_left_solid_mask) std::memcpy(out->out_left_solid_mask, corridor_.left_solid_mask, RPC_N_Y_BINS);
    if (out->out_right_solid_mask) std::memcpy(out->out_right_solid_mask, corridor_.right_solid_mask, RPC_N_Y_BINS);
    if (out->out_zone_grid) std::memcpy(out->out_zone_grid, corridor_.zone_grid, RPC_GRID_CELLS);
    if (out->out_x_left_free_m) std::memcpy(out->out_x_left_free_m, corridor_.x_left_free_m, RPC_N_Y_BINS * sizeof(float));
    if (out->out_x_right_free_m) std::memcpy(out->out_x_right_free_m, corridor_.x_right_free_m, RPC_N_Y_BINS * sizeof(float));
    out->drivable_length_m = corridor_.drivable_length_m;
    out->blocked_by = corridor_.blocked_by;

    const auto t1 = std::chrono::steady_clock::now();
    out->proc_time_ms = std::chrono::duration<float, std::milli>(t1 - t0).count();
    return 0;
}

}  // namespace rpc
