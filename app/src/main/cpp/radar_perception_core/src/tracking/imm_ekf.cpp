/**
 * ========================================================================================
 * Stage 2B-1: 6D 2-Model CV/CA IMM-EKF Impl (`src/tracking/imm_ekf.cpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Implements the 6-state `[px, py, vx, vy, ax, ay]` Interacting Multiple Model Extended
 *   Kalman Filter blending Model 0 (Constant Velocity) and Model 1 (Constant Acceleration)
 *   with exact nonlinear polar measurement updates `(r, theta, vr)` in `double` precision.
 *
 * HOW IT WORKS:
 *   - `build_F_Q()`: constructs discrete transition `F` and process noise `Q` per model.
 *   - `ego_compensate_state()`: transforms position, velocity, accel & covariance by
 *     current frame SE(2) ego motion (`R6 * P * R6^T`), skipped at ZUPT standstill.
 *   - `imm_ekf_predict()`: Markov mixing -> per-model prediction -> Gaussian moment fusion.
 *   - `imm_ekf_update_polar()`: computes analytical 3x6 polar Jacobian `H`, innovation
 *     covariance `S`, Joseph-form covariance update (guaranteed PSD), Bayesian model
 *     probability update (clamped `[mu_min, mu_max]` to prevent mode lock), and returns NIS.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/tracking/imm_ekf.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.imm`
 * ========================================================================================
 */

#include "imm_ekf.hpp"
#include "tuning_params.hpp"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>

namespace rpc {

namespace {

// Builds 6x6 state transition F and process noise Q for model 0 (CV) or model 1 (CA).
void build_F_Q(int model_id, double dt, Mat6& F, Mat6& Q) {
    const ImmEkfTuning& t = kTuning.imm;
    const double dt2 = 0.5 * dt * dt;
    F = mat6_eye();
    Q = mat6_zero();
    F.m[0][2] = dt;
    F.m[1][3] = dt;

    constexpr int ix[3] = {0, 2, 4};  // Lateral block indices: [px, vx, ax]
    constexpr int iy[3] = {1, 3, 5};  // Longitudinal block indices: [py, vy, ay]

    if (model_id == 0) {
        // Model 0: Constant Velocity (rapidly damps acceleration toward zero)
        F.m[4][4] = t.cv_accel_decay;
        F.m[5][5] = t.cv_accel_decay;
        const double q_ax = t.cv_sa_lat * t.cv_sa_lat;
        const double q_ay = t.cv_sa_lon * t.cv_sa_lon;
        const double Gx[3] = {dt2, dt, t.cv_g_accel};
        for (int a = 0; a < 3; ++a) {
            for (int b = 0; b < 3; ++b) {
                const double g = Gx[a] * Gx[b];
                Q.m[ix[a]][ix[b]] = g * q_ax;
                Q.m[iy[a]][iy[b]] = g * q_ay;
            }
        }
    } else {
        // Model 1: Constant Acceleration (gentle jerk process noise)
        F.m[0][4] = dt2;
        F.m[1][5] = dt2;
        F.m[2][4] = dt;
        F.m[3][5] = dt;
        F.m[4][4] = t.ca_accel_decay;
        F.m[5][5] = t.ca_accel_decay;
        const double q_jx = t.ca_sj_lat * t.ca_sj_lat;
        const double q_jy = t.ca_sj_lon * t.ca_sj_lon;
        const double dt3 = (dt * dt * dt) / 6.0;
        const double Gj[3] = {dt3, dt2, dt};
        for (int a = 0; a < 3; ++a) {
            for (int b = 0; b < 3; ++b) {
                const double g = Gj[a] * Gj[b];
                Q.m[ix[a]][ix[b]] = g * q_jx;
                Q.m[iy[a]][iy[b]] = g * q_jy;
            }
        }
    }
}

// Rotates & translates 6D track state and covariance by ego motion (skipped at standstill).
void ego_compensate_state(Vec6& x, Mat6& P, const RpcEgoState& ego) {
    if (ego.is_standstill != 0) return;
    const double c = std::cos(static_cast<double>(ego.delta_yaw_rad));
    const double s = std::sin(static_cast<double>(ego.delta_yaw_rad));

    // Block-diagonal 6x6 rotation matrix: R6 = diag(R2, R2, R2) for [pos, vel, acc]
    Mat6 R6 = mat6_zero();
    for (int blk = 0; blk < 6; blk += 2) {
        R6.m[blk][blk] = c;
        R6.m[blk][blk + 1] = s;
        R6.m[blk + 1][blk] = -s;
        R6.m[blk + 1][blk + 1] = c;
    }

    const double rx = x.v[0] - static_cast<double>(ego.delta_x_m);
    const double ry = x.v[1] - static_cast<double>(ego.delta_y_m);
    x.v[0] = rx * c + ry * s;
    x.v[1] = -rx * s + ry * c;

    const double vx = x.v[2], vy = x.v[3];
    x.v[2] = vx * c + vy * s;
    x.v[3] = -vx * s + vy * c;

    const double ax = x.v[4], ay = x.v[5];
    x.v[4] = ax * c + ay * s;
    x.v[5] = -ax * s + ay * c;

    // P_new = R6 * P * R6^T
    Mat6 RP = mat6_mul(R6, P);
    P = mat6_mul_transpose_b(RP, R6);
}
}  // namespace

/** Initializes both CV and CA models identically with diagonal prior covariance `init_p0_diag`. */
void imm_ekf_init(ImmEkfState& st, double px, double py, double vx, double vy) {
    const ImmEkfTuning& t = kTuning.imm;
    Vec6 x0{{px, py, vx, vy, 0.0, 0.0}};
    Mat6 P0 = mat6_diag(
        t.init_p0_diag[0], t.init_p0_diag[1], t.init_p0_diag[2],
        t.init_p0_diag[3], t.init_p0_diag[4], t.init_p0_diag[5]
    );
    st.x_fused = x0;
    st.P_fused = P0;
    st.x_models[0] = x0;
    st.x_models[1] = x0;
    st.P_models[0] = P0;
    st.P_models[1] = P0;
    st.mu[0] = t.init_mu_cv;
    st.mu[1] = t.init_mu_ca;
}

/**
 * Evaluates nonlinear polar measurement model `h(x) = [r, atan2(px, py), vr]` and its exact
 * analytical 3x6 Jacobian `H = dh/dx` accounting for bumper-mounted sensor velocity `(v_sens_x, v_sens_y)`.
 */
void imm_ekf_polar_h_and_H(
    const Vec6& x,
    double v_sens_x,
    double v_sens_y,
    Vec3& h_out,
    Mat3x6& H_out
) {
    const double px = x.v[0];
    const double py = x.v[1];
    const double vx_rel = x.v[2] - v_sens_x;
    const double vy_rel = x.v[3] - v_sens_y;
    const double r2 = px * px + py * py;
    const double r2_safe = std::max(r2, 1e-6);
    const double r = std::sqrt(r2_safe);
    const double r3 = (r2 > 1e-6) ? (r2 * r) : 1e-6;
    const double th = std::atan2(px, py);
    const double dot_pv = px * vx_rel + py * vy_rel;
    const double vr = dot_pv / r;

    h_out.v[0] = r;
    h_out.v[1] = th;
    h_out.v[2] = vr;

    H_out = Mat3x6{};
    H_out.m[0][0] = px / r;
    H_out.m[0][1] = py / r;
    H_out.m[1][0] = py / r2_safe;
    H_out.m[1][1] = -px / r2_safe;
    H_out.m[2][0] = (vx_rel / r) - (px * dot_pv) / r3;
    H_out.m[2][1] = (vy_rel / r) - (py * dot_pv) / r3;
    H_out.m[2][2] = px / r;
    H_out.m[2][3] = py / r;
}

/** Fuses CV and CA state/covariance pairs via Gaussian moment matching weighted by `st.mu`. */
void imm_ekf_fuse(ImmEkfState& st) {
    const double w0 = st.mu[0];
    const double w1 = st.mu[1];
    Vec6 xf{};
    for (int i = 0; i < 6; ++i) {
        xf.v[i] = w0 * st.x_models[0].v[i] + w1 * st.x_models[1].v[i];
    }
    double d0[6], d1[6];
    for (int i = 0; i < 6; ++i) {
        d0[i] = st.x_models[0].v[i] - xf.v[i];
        d1[i] = st.x_models[1].v[i] - xf.v[i];
    }
    Mat6 Pf{};
    for (int i = 0; i < 6; ++i) {
        for (int j = 0; j < 6; ++j) {
            Pf.m[i][j] = w0 * (st.P_models[0].m[i][j] + d0[i] * d0[j]) +
                         w1 * (st.P_models[1].m[i][j] + d1[i] * d1[j]);
        }
    }
    st.x_fused = xf;
    st.P_fused = mat6_symmetrize(Pf);
}

/** Performs one IMM interaction (mixing), per-model CV/CA prediction, ego compensation, and fusion. */
void imm_ekf_predict(ImmEkfState& st, double dt, const RpcEgoState& ego) {
    const ImmEkfTuning& t = kTuning.imm;
    const double pi_trans[2][2] = {
        {t.pi_cv_to_cv, 1.0 - t.pi_cv_to_cv},
        {1.0 - t.pi_ca_to_ca, t.pi_ca_to_ca}
    };

    // 1. IMM interaction / mixing
    double c_bar[2];
    c_bar[0] = std::max(pi_trans[0][0] * st.mu[0] + pi_trans[1][0] * st.mu[1], 1e-6);
    c_bar[1] = std::max(pi_trans[0][1] * st.mu[0] + pi_trans[1][1] * st.mu[1], 1e-6);

    Vec6 x_mix[2];
    Mat6 P_mix[2];
    for (int j = 0; j < 2; ++j) {
        const double w0 = (pi_trans[0][j] * st.mu[0]) / c_bar[j];
        const double w1 = (pi_trans[1][j] * st.mu[1]) / c_bar[j];
        Vec6 xm{};
        for (int i = 0; i < 6; ++i) {
            xm.v[i] = w0 * st.x_models[0].v[i] + w1 * st.x_models[1].v[i];
        }
        double d0[6], d1[6];
        for (int i = 0; i < 6; ++i) {
            d0[i] = st.x_models[0].v[i] - xm.v[i];
            d1[i] = st.x_models[1].v[i] - xm.v[i];
        }
        Mat6 Pm{};
        for (int r = 0; r < 6; ++r) {
            for (int c = 0; c < 6; ++c) {
                Pm.m[r][c] = w0 * (st.P_models[0].m[r][c] + d0[r] * d0[c]) +
                             w1 * (st.P_models[1].m[r][c] + d1[r] * d1[c]);
            }
        }
        x_mix[j] = xm;
        P_mix[j] = Pm;
    }

    // 2. Per-model ego-compensated prediction
    for (int j = 0; j < 2; ++j) {
        Mat6 F, Q;
        build_F_Q(j, dt, F, Q);
        Vec6 xp = mat6_mul_vec6(F, x_mix[j]);
        Mat6 FP = mat6_mul(F, P_mix[j]);
        Mat6 Pp = mat6_mul_transpose_b(FP, F);
        for (int r = 0; r < 6; ++r) {
            for (int c = 0; c < 6; ++c) Pp.m[r][c] += Q.m[r][c];
        }
        ego_compensate_state(xp, Pp, ego);
        st.x_models[j] = xp;
        st.P_models[j] = mat6_symmetrize(Pp);
    }

    const double c_sum = c_bar[0] + c_bar[1];
    st.mu[0] = c_bar[0] / c_sum;
    st.mu[1] = c_bar[1] / c_sum;
    imm_ekf_fuse(st);
}

/** Updates both models with polar measurement `(r, th, vr)` using Joseph-form covariance; returns blended NIS. */
double imm_ekf_update_polar(
    ImmEkfState& st,
    const Vec3& z_polar,
    const Mat3& R_polar,
    double v_sens_x,
    double v_sens_y
) {
    const ImmEkfTuning& t = kTuning.imm;
    double likelihoods[2] = {1e-12, 1e-12};
    double nis_models[2] = {0.0, 0.0};

    for (int j = 0; j < 2; ++j) {
        const Vec6& xp = st.x_models[j];
        const Mat6& Pp = st.P_models[j];
        Vec3 h;
        Mat3x6 H;
        imm_ekf_polar_h_and_H(xp, v_sens_x, v_sens_y, h, H);

        Vec3 innov{{z_polar.v[0] - h.v[0], wrap_angle(z_polar.v[1] - h.v[1]), z_polar.v[2] - h.v[2]}};
        Mat3 S = mat3_innovation_cov(H, Pp, R_polar, 1e-5);
        Mat3 S_inv{};
        double det_S = 1e-6;
        if (!mat3_inv(S, S_inv, det_S)) {
            det_S = 1e-6;
            for (int d = 0; d < 3; ++d) {
                S_inv.m[d][d] = (std::fabs(S.m[d][d]) > 1e-9) ? (1.0 / S.m[d][d]) : 0.0;
            }
        }
        det_S = std::max(det_S, 1e-12);
        const double nis = mat3_quad_form(innov, S_inv);
        nis_models[j] = nis;

        Mat6x3 K = mat_kalman_gain(Pp, H, S_inv);
        Vec6 xu = xp;
        for (int r = 0; r < 6; ++r) {
            xu.v[r] += K.m[r][0] * innov.v[0] + K.m[r][1] * innov.v[1] + K.m[r][2] * innov.v[2];
        }
        st.x_models[j] = xu;
        st.P_models[j] = mat6_joseph_update(Pp, K, H, R_polar);
        likelihoods[j] = std::exp(-0.5 * std::min(nis, 30.0)) / std::sqrt(det_S);
    }

    // Bayesian model probability update with clamping to avoid mode lock-in
    double post[2] = {
        st.mu[0] * std::max(likelihoods[0], 1e-12),
        st.mu[1] * std::max(likelihoods[1], 1e-12)
    };
    const double post_sum = post[0] + post[1];
    if (post_sum > 0.0) {
        st.mu[0] = clamp_d(post[0] / post_sum, t.mu_min, t.mu_max);
        st.mu[1] = clamp_d(post[1] / post_sum, t.mu_min, t.mu_max);
        const double m_sum = st.mu[0] + st.mu[1];
        st.mu[0] /= m_sum;
        st.mu[1] /= m_sum;
    }
    imm_ekf_fuse(st);
    return st.mu[0] * nis_models[0] + st.mu[1] * nis_models[1];
}

}  // namespace rpc
