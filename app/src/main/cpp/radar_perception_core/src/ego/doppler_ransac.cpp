/**
 * ========================================================================================
 * Stage 0-A: Deterministic 2-Point Doppler RANSAC Impl (`src/ego/doppler_ransac.cpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Implements `compute_median_inplace()` and `estimate_doppler_ransac()` to recover 2D
 *   ego velocity `(vx_right_mps, vy_fwd_mps)` and consensus `inlier_ratio` strictly from
 *   raw radar radial velocities `(xr, yr, vr)` with zero RNG and zero heap allocations.
 *
 * HOW IT WORKS:
 *   1. Filters points inside `[ransac_min_range_m, ransac_max_range_m]` and computes
 *      unit line-of-sight vectors `(ux, uy)` = `(sin(az), cos(az))`.
 *   2. Evaluates two physics seeds first: pure forward `median(-vr / cos(az))` and
 *      standstill `(0, 0)`.
 *   3. Sweeps deterministic strided 2-point pairs solving `-(vx*ux + vy*uy) = vr`.
 *   4. Refines the winning inlier set with Tikhonov-regularized 2x2 least squares
 *      (heavier lateral L2 penalty `ransac_lat_reg` suppresses lateral drift).
 *
 * PYTHON MIRROR: `tools/radar_perception_core/ego/doppler_ransac.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.ego`
 * ========================================================================================
 */

#include "doppler_ransac.hpp"
#include "rpc_types.h"
#include "tuning_params.hpp"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>

namespace rpc {

/** Sorts `buf[0..count-1]` in place and returns its median (0.0 when empty). */
double compute_median_inplace(double* buf, int32_t count) {
    if (count <= 0) return 0.0;
    std::sort(buf, buf + count);
    const int32_t mid = count / 2;
    if ((count & 1) == 1) {
        return buf[mid];
    }
    return 0.5 * (buf[mid - 1] + buf[mid]);
}

/**
 * Estimates 2D sensor velocity (m/s, +X right, +Y forward) assuming stationary scenery
 * satisfies `vr = -(vx*ux + vy*uy)`. Returns zeroed struct if fewer than `ransac_min_points`.
 */
RansacResult estimate_doppler_ransac(
    int32_t n,
    const float* xr,
    const float* yr,
    const float* vr,
    double inlier_thresh
) {
    const EgoMotionTuning& t = kTuning.ego;
    RansacResult res{};
    if (n < t.ransac_min_points) return res;
    if (n > RPC_MAX_POINTS) n = RPC_MAX_POINTS;

    // Pre-allocated stack buffers (no malloc/new on 20 Hz real-time radar thread)
    double ux[RPC_MAX_POINTS];       // Unit LOS x = xr / R = sin(azimuth)
    double uy[RPC_MAX_POINTS];       // Unit LOS y = yr / R = cos(azimuth)
    double v[RPC_MAX_POINTS];        // Raw radial Doppler velocity (m/s)
    double fwd_est[RPC_MAX_POINTS];  // Per-point forward speed candidates -vr / cos(az)

    int32_t m = 0;
    int32_t fwd_cnt = 0;
    for (int32_t i = 0; i < n; ++i) {
        const double x = static_cast<double>(xr[i]);
        const double y = static_cast<double>(yr[i]);
        const double rr = std::hypot(x, y);
        if (rr >= t.ransac_min_range_m && rr <= t.ransac_max_range_m) {
            const double uxi = x / rr;
            const double uyi = y / rr;
            const double vi = static_cast<double>(vr[i]);
            ux[m] = uxi;
            uy[m] = uyi;
            v[m] = vi;
            if (uyi > t.ransac_fwd_uy_min) {
                fwd_est[fwd_cnt++] = -vi / uyi;
            }
            ++m;
        }
    }
    if (m < t.ransac_min_points) return res;

    // Hypothesis 0: pure forward motion (vx = 0) seeded by median(-vr / cos(az))
    double best_vy = (fwd_cnt > 0) ? compute_median_inplace(fwd_est, fwd_cnt) : 0.0;
    best_vy = clamp_d(best_vy, t.ransac_vy_min_mps, t.ransac_vy_max_mps);
    double best_vx = 0.0;
    int32_t best_cnt = 0;
    for (int32_t i = 0; i < m; ++i) {
        if (std::fabs(v[i] + best_vy * uy[i]) < inlier_thresh) {
            ++best_cnt;
        }
    }

    // Hypothesis 1: standstill seed (vx = 0, vy = 0)
    int32_t zero_cnt = 0;
    for (int32_t i = 0; i < m; ++i) {
        if (std::fabs(v[i]) < inlier_thresh) {
            ++zero_cnt;
        }
    }
    if (zero_cnt > best_cnt) {
        best_cnt = zero_cnt;
        best_vx = 0.0;
        best_vy = 0.0;
    }

    // Deterministic strided 2-point pairs across up to 16 angularly spread points
    const int32_t max_seeds = t.ransac_max_seed_samples;
    const int32_t stride = std::max<int32_t>(1, m / max_seeds);
    int32_t cand_idx[32];  // Upper bound safety for max_seeds <= 32
    int32_t k = 0;
    for (int32_t idx = 0; idx < m && k < max_seeds && k < 32; idx += stride) {
        cand_idx[k++] = idx;
    }

    // Solve 2x2 linear system: -(vx*ux_i + vy*uy_i) = vr_i for each valid pair
    for (int32_t a = 0; a < k; ++a) {
        const int32_t i = cand_idx[a];
        for (int32_t b = a + 1; b < k; ++b) {
            const int32_t j = cand_idx[b];
            const double det = ux[i] * uy[j] - ux[j] * uy[i];
            if (std::fabs(det) < t.ransac_pair_det_min) continue;
            const double cvx = (-v[i] * uy[j] + v[j] * uy[i]) / det;
            const double cvy = (-ux[i] * v[j] + ux[j] * v[i]) / det;
            if (std::fabs(cvx) > t.ransac_vx_max_abs_mps ||
                cvy < t.ransac_vy_min_mps ||
                cvy > t.ransac_vy_max_mps) {
                continue;
            }

            int32_t cnt = 0;
            for (int32_t p = 0; p < m; ++p) {
                if (std::fabs(v[p] + cvx * ux[p] + cvy * uy[p]) < inlier_thresh) {
                    ++cnt;
                }
            }
            if (cnt > best_cnt) {
                best_cnt = cnt;
                best_vx = cvx;
                best_vy = cvy;
            }
        }
    }

    // Tikhonov-regularized 2x2 least squares refinement on the winning inlier set.
    // Heavy L2 penalty on vx (ransac_lat_reg=2.0) prevents lateral velocity hallucination on narrow roads.
    if (best_cnt >= t.ransac_min_ls_inliers) {
        double a00 = t.ransac_lat_reg;
        double a01 = 0.0;
        double a11 = t.ransac_lon_reg;
        double r0 = 0.0;
        double r1 = 0.0;
        for (int32_t p = 0; p < m; ++p) {
            if (std::fabs(v[p] + best_vx * ux[p] + best_vy * uy[p]) < inlier_thresh) {
                const double u_in = -ux[p];
                const double v_in = -uy[p];
                const double b_in = v[p];
                a00 += u_in * u_in;
                a01 += u_in * v_in;
                a11 += v_in * v_in;
                r0 += u_in * b_in;
                r1 += v_in * b_in;
            }
        }
        const double det2 = a00 * a11 - a01 * a01;
        if (std::fabs(det2) > t.ransac_det2_min) {
            best_vx = clamp_d((a11 * r0 - a01 * r1) / det2, -t.ransac_vx_max_abs_mps, t.ransac_vx_max_abs_mps);
            best_vy = clamp_d((-a01 * r0 + a00 * r1) / det2, t.ransac_vy_min_mps, t.ransac_vy_max_mps);
            best_cnt = 0;
            for (int32_t p = 0; p < m; ++p) {
                if (std::fabs(v[p] + best_vx * ux[p] + best_vy * uy[p]) < inlier_thresh) {
                    ++best_cnt;
                }
            }
        }
    }

    res.vx_right_mps = best_vx;
    res.vy_fwd_mps = best_vy;
    res.inlier_ratio = static_cast<double>(best_cnt) / static_cast<double>(m);
    return res;
}

}  // namespace rpc
