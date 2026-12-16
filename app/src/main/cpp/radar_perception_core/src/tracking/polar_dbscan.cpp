#include "polar_dbscan.hpp"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

namespace rpc {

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

    double eps_th[RPC_MAX_POINTS];
    for (int32_t i = 0; i < n; ++i) {
        const double ri = static_cast<double>(range_m[i]);
        eps_th[i] = std::max(min_az_rad, std::atan2(veh_width_m, std::max(ri, 2.0)));
    }

    auto are_neighbors = [&](int32_t i, int32_t j) -> bool {
        const double dr = (static_cast<double>(range_m[i]) - static_cast<double>(range_m[j])) * inv_eps_r;
        const double dth_raw = wrap_angle(static_cast<double>(azimuth_rad[i]) - static_cast<double>(azimuth_rad[j]));
        const double eps_th_pair = 0.5 * (eps_th[i] + eps_th[j]);
        const double dth = dth_raw / eps_th_pair;
        const double dvr = (static_cast<double>(world_vr_mps[i]) - static_cast<double>(world_vr_mps[j])) * inv_eps_vr;
        return (dr * dr + dth * dth + dvr * dvr) <= 1.0;
    };

    uint8_t is_core[RPC_MAX_POINTS]{};
    for (int32_t i = 0; i < n; ++i) {
        int32_t cnt = 1;  // self
        for (int32_t j = 0; j < n; ++j) {
            if (i == j) continue;
            if (are_neighbors(i, j)) {
                if (++cnt >= min_pts) break;
            }
        }
        is_core[i] = (cnt >= min_pts) ? 1 : 0;
    }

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
