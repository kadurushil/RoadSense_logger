/**
 * ========================================================================================
 * Stage 2B-2: 2D Polar + Doppler DBSCAN Impl (`src/tracking/polar_dbscan.cpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Clusters unallocated dynamic radar points in range-adaptive 2D polar + Doppler space
 *   `(range, azimuth, world_vr)` to seed new tentative tracks without using noisy elevation Z.
 *
 * HOW IT WORKS:
 *   1. Precomputes range-adaptive angular epsilon `max(min_az_rad, atan2(veh_width_m, R))`
 *      so close cars do not shatter and far cars stay separable.
 *   2. Marks core points whose elliptical normalized distance `(dr^2 + dth^2 + dvr^2) <= 1`
 *      covers at least `min_pts` neighbors.
 *   3. Expands clusters via iterative BFS using fixed stack queues (zero heap allocation).
 *   4. Optionally emits 1-point clusters for bright isolated far-field vehicles/motorcycles.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/tracking/polar_dbscan.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.dbscan`
 * ========================================================================================
 */

#include "polar_dbscan.hpp"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

namespace rpc {

/**
 * Runs 2D elliptical polar+Doppler DBSCAN on `n` unallocated dynamic points.
 * Writes flat cluster slices into `out.member_indices` via `cluster_offset` and `cluster_size`.
 */
void run_polar_dbscan_2d(
    int32_t n,
    const float* range_m,
    const float* azimuth_rad,
    const float* world_vr_mps,
    const float* excess_snr_db,
    PolarDbscanOutput& out,
    double eps_r_m,
    double min_az_deg,
    double veh_width_m,
    double eps_vr_mps,
    int32_t min_pts,
    bool allow_single_pt_far_birth,
    double single_pt_min_range_m,
    double single_pt_min_excess_snr_db,
    double single_pt_min_abs_wvr_mps,
    double single_pt_max_abs_x_m
) {
    out.num_clusters = 0;
    if (n <= 0) return;
    if (n > RPC_MAX_POINTS) n = RPC_MAX_POINTS;

    const double min_az_rad = min_az_deg * kDegToRad;
    const double inv_eps_r = 1.0 / eps_r_m;
    const double inv_eps_vr = 1.0 / eps_vr_mps;

    // Precompute range-adaptive angular neighborhood eps_theta(R)
    double eps_th[RPC_MAX_POINTS];
    for (int32_t i = 0; i < n; ++i) {
        const double ri = static_cast<double>(range_m[i]);
        eps_th[i] = std::max(min_az_rad, std::atan2(veh_width_m, std::max(ri, 2.0)));
    }

    // Elliptical polar+Doppler distance test (ZERO Z-axis usage!)
    auto are_neighbors = [&](int32_t i, int32_t j) -> bool {
        const double dr = (static_cast<double>(range_m[i]) - static_cast<double>(range_m[j])) * inv_eps_r;
        const double dth_raw = wrap_angle(static_cast<double>(azimuth_rad[i]) - static_cast<double>(azimuth_rad[j]));
        const double eps_th_pair = 0.5 * (eps_th[i] + eps_th[j]);
        const double dth = dth_raw / eps_th_pair;
        const double dvr = (static_cast<double>(world_vr_mps[i]) - static_cast<double>(world_vr_mps[j])) * inv_eps_vr;
        return (dr * dr + dth * dth + dvr * dvr) <= 1.0;
    };

    // Identify core points (neighbor count including self >= min_pts)
    uint8_t is_core[RPC_MAX_POINTS]{};
    for (int32_t i = 0; i < n; ++i) {
        int32_t cnt = 1;
        for (int32_t j = 0; j < n; ++j) {
            if (i == j) continue;
            if (are_neighbors(i, j)) {
                if (++cnt >= min_pts) break;
            }
        }
        is_core[i] = (cnt >= min_pts) ? 1 : 0;
    }

    // Standard BFS cluster expansion over fixed stack queue
    uint8_t visited[RPC_MAX_POINTS]{};
    int32_t queue[RPC_MAX_POINTS];
    int32_t total_stored = 0;

    for (int32_t i = 0; i < n; ++i) {
        if (visited[i] != 0 || is_core[i] == 0) continue;
        if (out.num_clusters >= kMaxDbscanClusters) break;

        const int32_t cl_idx = out.num_clusters;
        out.cluster_offset[cl_idx] = total_stored;
        visited[i] = 1;
        int32_t q_head = 0, q_tail = 0;
        queue[q_tail++] = i;

        while (q_head < q_tail) {
            const int32_t curr = queue[q_head++];
            out.member_indices[total_stored++] = curr;
            if (is_core[curr] != 0) {
                for (int32_t nb = 0; nb < n; ++nb) {
                    if (visited[nb] == 0 && are_neighbors(curr, nb)) {
                        visited[nb] = 1;
                        queue[q_tail++] = nb;
                    }
                }
            }
        }
        out.cluster_size[cl_idx] = total_stored - out.cluster_offset[cl_idx];
        ++out.num_clusters;
    }

    // Optional single-point birth for isolated fast far-field cars / motorcycles
    if (allow_single_pt_far_birth) {
        for (int32_t i = 0; i < n; ++i) {
            if (visited[i] != 0) continue;
            if (out.num_clusters >= kMaxDbscanClusters) break;
            const double ri = static_cast<double>(range_m[i]);
            const double lat_x = std::fabs(ri * std::sin(static_cast<double>(azimuth_rad[i])));
            if (ri >= single_pt_min_range_m &&
                lat_x <= single_pt_max_abs_x_m &&
                static_cast<double>(excess_snr_db[i]) >= single_pt_min_excess_snr_db &&
                std::fabs(static_cast<double>(world_vr_mps[i])) >= single_pt_min_abs_wvr_mps) {
                const int32_t cl_idx = out.num_clusters++;
                out.cluster_offset[cl_idx] = total_stored;
                out.cluster_size[cl_idx] = 1;
                out.member_indices[total_stored++] = i;
            }
        }
    }
}

}  // namespace rpc
