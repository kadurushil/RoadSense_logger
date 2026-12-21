#pragma once

/**
 * ========================================================================================
 * Stage 2B-2: 2D Polar + Doppler Range-Adaptive DBSCAN (`src/tracking/polar_dbscan.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Clusters unallocated dynamic radar points (not claimed by any existing GTRACK slot)
 *   into candidate birth clusters for new dynamic tracks.
 *
 * HOW IT WORKS:
 *   1. Elliptical polar+Doppler adjacency:
 *        (dR / eps_r)^2 + (dTheta / eps_theta(R))^2 + (dVr / eps_vr)^2 <= 1
 *      where eps_theta(R) = max(min_az_deg, atan2(veh_width_m, R)).
 *   2. Uses min_pts = 2 plus optional single-point birth for isolated fast far targets.
 *   3. Fixed stack arrays only (zero heap allocation).
 *
 * VS. OLD ONBOARD TI TLV3 TRACKER:
 *   Legacy 3D Cartesian DBSCAN included noisy raw Z (20.5%-28.3% cluster shatter) and
 *   imposed an 80-pt raw-SNR cap where bright signboards starved real cars.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/tracking/polar_dbscan.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.dbscan`
 * ========================================================================================
 */

#include "rpc_types.h"
#include "tuning_params.hpp"

#include <cstdint>

namespace rpc {

constexpr int32_t kMaxDbscanClusters = 256;

struct PolarDbscanOutput {
    int32_t member_indices[RPC_MAX_POINTS];
    int32_t cluster_offset[kMaxDbscanClusters];
    int32_t cluster_size[kMaxDbscanClusters];
    int32_t num_clusters = 0;
};

/** Clusters unallocated dynamic points in 2D polar + Doppler space. */
void run_polar_dbscan_2d(
    int32_t n,
    const float* range_m,
    const float* azimuth_rad,
    const float* world_vr_mps,
    const float* excess_snr_db,
    PolarDbscanOutput& out,
    double eps_r_m = kTuning.dbscan.eps_r_m,
    double min_az_deg = kTuning.dbscan.min_az_deg,
    double veh_width_m = kTuning.dbscan.veh_width_m,
    double eps_vr_mps = kTuning.dbscan.eps_vr_mps,
    int32_t min_pts = kTuning.dbscan.min_pts,
    bool allow_single_pt_far_birth = kTuning.dbscan.allow_single_pt_far_birth,
    double single_pt_min_range_m = kTuning.dbscan.single_pt_min_range_m,
    double single_pt_min_excess_snr_db = kTuning.dbscan.single_pt_min_excess_snr_db,
    double single_pt_min_abs_wvr_mps = kTuning.dbscan.single_pt_min_abs_wvr_mps,
    double single_pt_max_abs_x_m = kTuning.dbscan.single_pt_max_abs_x_m
);

}  // namespace rpc
