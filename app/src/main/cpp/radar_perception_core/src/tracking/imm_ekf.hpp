#pragma once

/**
 * ========================================================================================
 * Stage 2B-1: 6D 2-Model CV/CA IMM-EKF (`src/tracking/imm_ekf.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Implements a fixed-size, zero-allocation 6-state Interacting Multiple Model EKF
 *   (CV + CA) for dynamic radar tracks with exact ego-motion compensation.
 *   State vector: `x = [px, py, vx_world, vy_world, ax_world, ay_world]`.
 *
 * HOW IT WORKS:
 *   - Prediction mixes CV (model 0) & CA (model 1) via Markov matrix `kTuning.imm`,
 *     applies `F, Q`, and rotates/translates state & covariance into the new sensor frame.
 *   - Measurement update uses exact native polar Jacobian `H = d[r, th, vr]/dx` and the
 *     numerically stable Joseph form `P_u = (I - K H) P (I - K H)^T + K R K^T`.
 *
 * VS. OLD ONBOARD TI TLV3 TRACKER:
 *   Adapts smoothly to hard braking/acceleration/cut-ins and compensates ego turns
 *   without 7D turn-rate omega Jacobian blowups.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/tracking/imm_ekf.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.imm`
 * ========================================================================================
 */

#include "rpc_types.h"
#include "../math/matrix_ops.hpp"

#include <cstdint>

namespace rpc {

struct ImmEkfState {
    Vec6 x_fused;          // Moment-matched fused 6D state
    Mat6 P_fused;          // Moment-matched fused 6x6 covariance
    Vec6 x_models[2];      // [0] = Constant Velocity (CV), [1] = Constant Acceleration (CA)
    Mat6 P_models[2];      // Per-model 6x6 covariances
    double mu[2];          // IMM mode probabilities [mu_CV, mu_CA], sum == 1
};

/** Initializes a fresh 2-model CV/CA IMM-EKF state using `kTuning.imm` priors. */
void imm_ekf_init(ImmEkfState& st, double px, double py, double vx, double vy);

/** Computes polar measurement h(x) = [r, theta, vr] and exact 3x6 Jacobian H = dh/dx. */
void imm_ekf_polar_h_and_H(
    const Vec6& x,
    double v_sens_x,
    double v_sens_y,
    Vec3& h_out,
    Mat3x6& H_out
);

/** Moment-matches the 2 Gaussian modes according to mode probabilities `mu`. */
void imm_ekf_fuse(ImmEkfState& st);

/** Executes IMM mixing + per-model CV/CA prediction + exact ego-motion compensation. */
void imm_ekf_predict(ImmEkfState& st, double dt, const RpcEgoState& ego);

/** Executes 2-model polar EKF Joseph update and returns fused NIS (chi2_3). */
double imm_ekf_update_polar(
    ImmEkfState& st,
    const Vec3& z_polar,
    const Mat3& R_polar,
    double v_sens_x,
    double v_sens_y
);

}  // namespace rpc
