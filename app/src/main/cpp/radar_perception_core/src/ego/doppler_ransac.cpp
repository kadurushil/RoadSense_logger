#include "doppler_ransac.hpp"
#include "rpc_types.h"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>

namespace rpc {

double compute_median_inplace(double* buf, int32_t count) {
    if (count <= 0) return 0.0;
    std::sort(buf, buf + count);
    const int32_t mid = count / 2;
    if ((count & 1) == 1) {
        return buf[mid];
    }
    return 0.5 * (buf[mid - 1] + buf[mid]);
}

RansacResult estimate_doppler_ransac(
    int32_t n,
    const float* xr,
    const float* yr,
    const float* vr,
    double inlier_thresh
) {
    RansacResult res{};
    if (n < 4) return res;
    if (n > RPC_MAX_POINTS) n = RPC_MAX_POINTS;

    double ux[RPC_MAX_POINTS];
    double uy[RPC_MAX_POINTS];
    double v[RPC_MAX_POINTS];
    double fwd_est[RPC_MAX_POINTS];

    int32_t m = 0;
    int32_t fwd_cnt = 0;
    for (int32_t i = 0; i < n; ++i) {
        const double x = static_cast<double>(xr[i]);
        const double y = static_cast<double>(yr[i]);
        const double rr = std::hypot(x, y);
        if (rr >= 1.5 && rr <= 80.0) {
            const double uxi = x / rr;
            const double uyi = y / rr;
            const double vi = static_cast<double>(vr[i]);
            ux[m] = uxi;
            uy[m] = uyi;
            v[m] = vi;
            if (uyi > 0.35) {
                fwd_est[fwd_cnt++] = -vi / uyi;
            }
            ++m;
        }
    }
    if (m < 4) return res;

    // Hypothesis 0: pure forward motion (vx = 0) median seed
    double best_vy = (fwd_cnt > 0) ? compute_median_inplace(fwd_est, fwd_cnt) : 0.0;
    best_vy = clamp_d(best_vy, -15.0, 45.0);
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

    // Deterministic strided 2-point pairs across angularly separated points
    const int32_t stride = std::max<int32_t>(1, m / 16);
    int32_t cand_idx[16];
    int32_t k = 0;
    for (int32_t idx = 0; idx < m && k < 16; idx += stride) {
        cand_idx[k++] = idx;
    }

    for (int32_t a = 0; a < k; ++a) {
        const int32_t i = cand_idx[a];
        for (int32_t b = a + 1; b < k; ++b) {
            const int32_t j = cand_idx[b];
            const double det = ux[i] * uy[j] - ux[j] * uy[i];
            if (std::fabs(det) < 0.16) continue;
            const double cvx = (-v[i] * uy[j] + v[j] * uy[i]) / det;
            const double cvy = (-ux[i] * v[j] + ux[j] * v[i]) / det;
            if (std::fabs(cvx) > 4.0 || cvy < -15.0 || cvy > 45.0) continue;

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

    // Tikhonov-regularized 2x2 least squares on consensus inliers
    if (best_cnt >= 3) {
        double a00 = 2.0;
        double a01 = 0.0;
        double a11 = 0.02;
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
        if (std::fabs(det2) > 1e-6) {
            best_vx = clamp_d((a11 * r0 - a01 * r1) / det2, -4.0, 4.0);
            best_vy = clamp_d((-a01 * r0 + a00 * r1) / det2, -15.0, 45.0);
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
