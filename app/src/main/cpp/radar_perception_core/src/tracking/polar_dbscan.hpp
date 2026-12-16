#pragma once

#include "rpc_types.h"

#include <cstdint>

namespace rpc {

constexpr int32_t kMaxDbscanClusters = 256;

struct PolarDbscanOutput {
    int32_t member_indices[RPC_MAX_POINTS];
    int32_t cluster_offset[kMaxDbscanClusters];
    int32_t cluster_size[kMaxDbscanClusters];
    int32_t num_clusters = 0;
};

/**
 * Stage 2B-1: Strictly 2D Sensor-Native Polar + Doppler Range-Adaptive DBSCAN.
 * Zero dynamic allocation; standalone liftable for embedded DSP/MCU firmware.
 * 1:1 mirror of tools/radar_perception_core/polar_dbscan.py.
 */
void run_polar_dbscan_2d(
    int32_t n,
    const float* range_m,
    const float* azimuth_rad,
    const float* world_vr_mps,
    const float* excess_snr_db,
    PolarDbscanOutput& out,
    double eps_r_m = 2.0,
    double min_az_deg = 4.5,
    double veh_width_m = 2.3,
    double eps_vr_mps = 1.35,
    int32_t min_pts = 2,
    bool allow_single_pt_far_birth = true,
    double single_pt_min_range_m = 18.0,
    double single_pt_min_excess_snr_db = 0.0,
    double single_pt_min_abs_wvr_mps = 1.6,
    double single_pt_max_abs_x_m = 8.5
);

}  // namespace rpc
