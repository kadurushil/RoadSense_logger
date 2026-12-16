#pragma once

#include <cstdint>

namespace rpc {

struct RansacResult {
    double vx_right_mps = 0.0;
    double vy_fwd_mps = 0.0;
    double inlier_ratio = 0.0;
};

/**
 * Deterministic 2-point Doppler RANSAC with Tikhonov-regularized 2x2 least squares.
 * Zero dynamic allocation (uses stack/scratch arrays bounded by RPC_MAX_POINTS).
 * Directly portable to embedded Cortex-R4F / C674x DSP.
 */
RansacResult estimate_doppler_ransac(
    int32_t n,
    const float* xr,
    const float* yr,
    const float* vr,
    double inlier_thresh = 0.55
);

/** Computes exact median of `count` doubles (modifies `buf` in place). */
double compute_median_inplace(double* buf, int32_t count);

}  // namespace rpc
