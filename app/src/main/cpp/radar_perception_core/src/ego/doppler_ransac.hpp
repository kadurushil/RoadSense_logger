#pragma once

/**
 * ========================================================================================
 * Stage 0-A: Deterministic 2-Point Doppler RANSAC (`src/ego/doppler_ransac.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Estimates instantaneous 2D ego velocity `(vx_right, vy_fwd)` and consensus
 *   `inlier_ratio` strictly from raw radar detections `(xr, yr, vr)`.
 *
 * HOW IT WORKS:
 *   1. Converts valid points (`[1.5m, 80.0m]`) to unit LOS vectors `(ux, uy)`.
 *   2. Scores Hypothesis 0 (pure forward median seed) and Hypothesis 1 (standstill 0,0).
 *   3. Tests deterministic strided 2-point pairs (zero RNG -> reproducible across PC/Android).
 *   4. Refines consensus inliers with Tikhonov-regularized 2x2 least squares.
 *
 * VS. OLD ONBOARD TI TLV3 TRACKER:
 *   The legacy TI MRR120 tracker had NO pure-radar ego-velocity estimator and relied
 *   solely on lagged TLV5 CAN speed. This solver gives 0 ms-lag chirp-exact ego speed.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/ego/doppler_ransac.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.ego`
 * ========================================================================================
 */

#include <cstdint>

namespace rpc {

struct RansacResult {
    double vx_right_mps = 0.0;   // Estimated lateral ego velocity (+right, m/s)
    double vy_fwd_mps = 0.0;     // Estimated longitudinal ego velocity (+fwd, m/s)
    double inlier_ratio = 0.0;   // Fraction of valid points matching radial velocity model [0..1]
};

/**
 * Deterministic 2-point Doppler RANSAC with Tikhonov-regularized 2x2 least squares.
 * Zero dynamic allocation (fixed stack arrays bounded by RPC_MAX_POINTS).
 */
RansacResult estimate_doppler_ransac(
    int32_t n,
    const float* xr,
    const float* yr,
    const float* vr,
    double inlier_thresh = 0.55
);

/** Computes exact median of `count` doubles (sorts `buf` in place). */
double compute_median_inplace(double* buf, int32_t count);

}  // namespace rpc
