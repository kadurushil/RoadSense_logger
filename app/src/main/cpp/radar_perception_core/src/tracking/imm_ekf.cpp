#include "imm_ekf.hpp"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>

namespace rpc {

namespace {
constexpr double kPiTrans[2][2] = {{0.94, 0.06}, {0.10, 0.90}};

void build_F_Q(int model_id, double dt, Mat6& F, Mat6& Q) {
    const double dt2 = 0.5 * dt * dt;
    F = mat6_eye();
    Q = mat6_zero();
    F.m[0][2] = dt;
    F.m[1][3] = dt;

    constexpr int ix[3] = {0, 2, 4};
    constexpr int iy[3] = {1, 3, 5};

    if (model_id == 0) {
        // CV model
        F.m[4][4] = 0.4;
        F.m[5][5] = 0.4;
        const double q_ax = 0.55 * 0.55;
        const double q_ay = 1.20 * 1.20;
        const double Gx[3] = {dt2, dt, 0.2};
        for (int a = 0; a < 3; ++a) {
            for (int b = 0; b < 3; ++b) {
                const double g = Gx[a] * Gx[b];
                Q.m[ix[a]][ix[b]] = g * q_ax;
                Q.m[iy[a]][iy[b]] = g * q_ay;
            }
        }
    } else {
        // CA model
        F.m[0][4] = dt2;
        F.m[1][5] = dt2;
        F.m[2][4] = dt;
        F.m[3][5] = dt;
        F.m[4][4] = 0.92;
        F.m[5][5] = 0.92;
        const double q_jx = 0.65 * 0.65;
        const double q_jy = 1.80 * 1.80;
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

void ego_compensate_state(Vec6& x, Mat6& P, const RpcEgoState& ego) {
    if (ego.is_standstill != 0) return;
    const double c = std::cos(static_cast<double>(ego.delta_yaw_rad));
    const double s = std::sin(static_cast<double>(ego.delta_yaw_rad));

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

    Mat6 RP = mat6_mul(R6, P);
    P = mat6_mul_transpose_b(RP, R6);
}
}  // namespace

void imm_ekf_init(ImmEkfState& st, double px, double py, double vx, double vy) {
    Vec6 x0{{px, py, vx, vy, 0.0, 0.0}};
    Mat6 P0 = mat6_diag(0.7, 0.7, 2.5, 2.0, 1.0, 1.8);
    st.x_fused = x0;
    st.P_fused = P0;
    st.x_models[0] = x0;
    st.x_models[1] = x0;
    st.P_models[0] = P0;
    st.P_models[1] = P0;
    st.mu[0] = 0.65;
    st.mu[1] = 0.35;
}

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

void imm_ekf_predict(ImmEkfState& st, double dt, const RpcEgoState& ego) {
    // 1. IMM interaction / mixing
    double c_bar[2];
    c_bar[0] = std::max(kPiTrans[0][0] * st.mu[0] + kPiTrans[1][0] * st.mu[1], 1e-6);
    c_bar[1] = std::max(kPiTrans[0][1] * st.mu[0] + kPiTrans[1][1] * st.mu[1], 1e-6);

    Vec6 x_mix[2];
    Mat6 P_mix[2];
    for (int j = 0; j < 2; ++j) {
        const double w0 = (kPiTrans[0][j] * st.mu[0]) / c_bar[j];
        const double w1 = (kPiTrans[1][j] * st.mu[1]) / c_bar[j];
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

double imm_ekf_update_polar(
    ImmEkfState& st,
    const Vec3& z_polar,
    const Mat3& R_polar,
    double v_sens_x,
    double v_sens_y
) {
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
            // Diagonal fallback if degenerate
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

    double post[2] = {
        st.mu[0] * std::max(likelihoods[0], 1e-12),
        st.mu[1] * std::max(likelihoods[1], 1e-12)
    };
    const double post_sum = post[0] + post[1];
    if (post_sum > 0.0) {
        st.mu[0] = clamp_d(post[0] / post_sum, 0.02, 0.98);
        st.mu[1] = clamp_d(post[1] / post_sum, 0.02, 0.98);
        const double m_sum = st.mu[0] + st.mu[1];
        st.mu[0] /= m_sum;
        st.mu[1] /= m_sum;
    }
    imm_ekf_fuse(st);
    return st.mu[0] * nis_models[0] + st.mu[1] * nis_models[1];
}

}  // namespace rpc
