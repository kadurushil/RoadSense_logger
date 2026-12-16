#pragma once

#include "rpc_types.h"
#include "../math/matrix_ops.hpp"

#include <cstdint>

namespace rpc {

/**
 * Single-track 6D 2-Model CV/CA IMM-EKF state & filter operations.
 * State vector: x = [px, py, vx_world, vy_world, ax_world, ay_world].
 *
 * Self-contained and zero-allocation so embedded firmware teams can lift this
 * module directly into Cortex-R4F / C674x onboard trackers.
 */
struct ImmEkfState {
    Vec6 x_fused;
    Mat6 P_fused;
    Vec6 x_models[2];
    Mat6 P_models[2];
    double mu[2];
};

/** Initializes a fresh 2-model CV/CA IMM-EKF state. */
void imm_ekf_init(ImmEkfState& st, double px, double py, double vx, double vy);

/** Computes polar measurement h(x) = [r, theta, vr] and 3x6 Jacobian H = dh/dx. */
void imm_ekf_polar_h_and_H(
    const Vec6& x,
    double v_sens_x,
    double v_sens_y,
    Vec3& h_out,
    Mat3x6& H_out
);

/** Fuses the 2 model states & covariances according to mode probabilities `mu`. */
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
