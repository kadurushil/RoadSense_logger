#pragma once

/**
 * ========================================================================================
 * Fixed-Size Zero-Allocation Linear Algebra (`src/math/matrix_ops.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Provides inline stack-allocated matrix/vector math (`Vec6`, `Mat6`, `Vec3`, `Mat3`,
 *   `Mat3x6`, `Mat6x3`) for the 6-state IMM-EKF and 3D polar Mahalanobis gating.
 *
 * HOW IT WORKS:
 *   - Zero heap allocations, zero Eigen/BLAS dependencies, pure `double` precision.
 *   - Includes symmetrization, matrix multiply/transpose helpers, and closed-form 3x3
 *     Cholesky/inverse/log-determinant helpers for Kalman innovation covariance `S`.
 *   - Designed so embedded MCU/DSP targets (Cortex-R4F / C674x) can compile this verbatim.
 *
 * VS. OLD ONBOARD TI TLV3 TRACKER:
 *   Avoids dynamic allocations and `float32` ill-conditioning when fusing tight polar
 *   Doppler variance (~0.1 m²/s²) with large far-range cross-range covariance (~10 m²).
 *
 * PYTHON MIRROR: NumPy vector/matrix ops in `tools/radar_perception_core/tracking/imm_ekf.py`
 * ========================================================================================
 */

#include <cmath>
#include <cstring>

namespace rpc {

/**
 * Lightweight, zero-allocation fixed-size linear algebra for 6D IMM-EKF & 3D polar gating.
 * Designed so embedded firmware teams (Cortex-R4F / C674x DSP) can lift this file directly.
 */
struct Vec6 {
    double v[6];
};

struct Mat6 {
    double m[6][6];
};

struct Vec3 {
    double v[3];
};

struct Mat3 {
    double m[3][3];
};

struct Mat3x6 {
    double m[3][6];
};

struct Mat6x3 {
    double m[6][3];
};

inline Vec6 vec6_zero() {
    Vec6 r{};
    return r;
}

inline Mat6 mat6_zero() {
    Mat6 r{};
    return r;
}

inline Mat6 mat6_eye() {
    Mat6 r{};
    for (int i = 0; i < 6; ++i) r.m[i][i] = 1.0;
    return r;
}

inline Mat6 mat6_diag(double d0, double d1, double d2, double d3, double d4, double d5) {
    Mat6 r{};
    r.m[0][0] = d0;
    r.m[1][1] = d1;
    r.m[2][2] = d2;
    r.m[3][3] = d3;
    r.m[4][4] = d4;
    r.m[5][5] = d5;
    return r;
}

inline Vec6 mat6_mul_vec6(const Mat6& A, const Vec6& x) {
    Vec6 out{};
    for (int i = 0; i < 6; ++i) {
        double s = 0.0;
        for (int j = 0; j < 6; ++j) s += A.m[i][j] * x.v[j];
        out.v[i] = s;
    }
    return out;
}

inline Mat6 mat6_mul(const Mat6& A, const Mat6& B) {
    Mat6 out{};
    for (int i = 0; i < 6; ++i) {
        for (int k = 0; k < 6; ++k) {
            const double aik = A.m[i][k];
            if (aik == 0.0) continue;
            for (int j = 0; j < 6; ++j) {
                out.m[i][j] += aik * B.m[k][j];
            }
        }
    }
    return out;
}

inline Mat6 mat6_mul_transpose_b(const Mat6& A, const Mat6& B) {
    Mat6 out{};
    for (int i = 0; i < 6; ++i) {
        for (int j = 0; j < 6; ++j) {
            double s = 0.0;
            for (int k = 0; k < 6; ++k) s += A.m[i][k] * B.m[j][k];
            out.m[i][j] = s;
        }
    }
    return out;
}

inline Mat6 mat6_symmetrize(const Mat6& P) {
    Mat6 out{};
    for (int i = 0; i < 6; ++i) {
        for (int j = 0; j < 6; ++j) {
            out.m[i][j] = 0.5 * (P.m[i][j] + P.m[j][i]);
        }
    }
    return out;
}

/** Computes S = H * P * H^T + R + eps * I_3. */
inline Mat3 mat3_innovation_cov(const Mat3x6& H, const Mat6& P, const Mat3& R, double eps = 1e-5) {
    double HP[3][6]{};
    for (int i = 0; i < 3; ++i) {
        for (int k = 0; k < 6; ++k) {
            const double hik = H.m[i][k];
            if (hik == 0.0) continue;
            for (int j = 0; j < 6; ++j) HP[i][j] += hik * P.m[k][j];
        }
    }
    Mat3 S{};
    for (int i = 0; i < 3; ++i) {
        for (int j = 0; j < 3; ++j) {
            double s = R.m[i][j];
            for (int k = 0; k < 6; ++k) s += HP[i][k] * H.m[j][k];
            S.m[i][j] = s;
        }
        S.m[i][i] += eps;
    }
    return S;
}

/** Closed-form 3x3 determinant and inverse. Returns false if singular. */
inline bool mat3_inv(const Mat3& A, Mat3& inv_out, double& det_out) {
    const double a00 = A.m[0][0], a01 = A.m[0][1], a02 = A.m[0][2];
    const double a10 = A.m[1][0], a11 = A.m[1][1], a12 = A.m[1][2];
    const double a20 = A.m[2][0], a21 = A.m[2][1], a22 = A.m[2][2];

    const double c00 = a11 * a22 - a12 * a21;
    const double c01 = a12 * a20 - a10 * a22;
    const double c02 = a10 * a21 - a11 * a20;

    const double det = a00 * c00 + a01 * c01 + a02 * c02;
    det_out = det;
    if (std::fabs(det) < 1e-15 || !std::isfinite(det)) {
        return false;
    }
    const double inv_det = 1.0 / det;
    inv_out.m[0][0] = c00 * inv_det;
    inv_out.m[0][1] = (a02 * a21 - a01 * a22) * inv_det;
    inv_out.m[0][2] = (a01 * a12 - a02 * a11) * inv_det;
    inv_out.m[1][0] = c01 * inv_det;
    inv_out.m[1][1] = (a00 * a22 - a02 * a20) * inv_det;
    inv_out.m[1][2] = (a02 * a10 - a00 * a12) * inv_det;
    inv_out.m[2][0] = c02 * inv_det;
    inv_out.m[2][1] = (a01 * a20 - a00 * a21) * inv_det;
    inv_out.m[2][2] = (a00 * a11 - a01 * a10) * inv_det;
    return true;
}

inline double mat3_quad_form(const Vec3& v, const Mat3& M) {
    double s = 0.0;
    for (int i = 0; i < 3; ++i) {
        double row = 0.0;
        for (int j = 0; j < 3; ++j) row += M.m[i][j] * v.v[j];
        s += v.v[i] * row;
    }
    return s;
}

/** Computes Kalman gain K = P * H^T * S_inv (6x3). */
inline Mat6x3 mat_kalman_gain(const Mat6& P, const Mat3x6& H, const Mat3& S_inv) {
    Mat6x3 PHt{};
    for (int i = 0; i < 6; ++i) {
        for (int j = 0; j < 3; ++j) {
            double s = 0.0;
            for (int k = 0; k < 6; ++k) s += P.m[i][k] * H.m[j][k];
            PHt.m[i][j] = s;
        }
    }
    Mat6x3 K{};
    for (int i = 0; i < 6; ++i) {
        for (int j = 0; j < 3; ++j) {
            double s = 0.0;
            for (int k = 0; k < 3; ++k) s += PHt.m[i][k] * S_inv.m[k][j];
            K.m[i][j] = s;
        }
    }
    return K;
}

/** Computes Joseph-form covariance update: P_u = (I - K H) P (I - K H)^T + K R K^T. */
inline Mat6 mat6_joseph_update(const Mat6& P, const Mat6x3& K, const Mat3x6& H, const Mat3& R) {
    Mat6 IKH = mat6_eye();
    for (int i = 0; i < 6; ++i) {
        for (int j = 0; j < 6; ++j) {
            double s = 0.0;
            for (int k = 0; k < 3; ++k) s += K.m[i][k] * H.m[k][j];
            IKH.m[i][j] -= s;
        }
    }
    Mat6 tmp = mat6_mul(IKH, P);
    Mat6 Pu = mat6_mul_transpose_b(tmp, IKH);

    Mat6x3 KR{};
    for (int i = 0; i < 6; ++i) {
        for (int j = 0; j < 3; ++j) {
            double s = 0.0;
            for (int k = 0; k < 3; ++k) s += K.m[i][k] * R.m[k][j];
            KR.m[i][j] = s;
        }
    }
    for (int i = 0; i < 6; ++i) {
        for (int j = 0; j < 6; ++j) {
            double s = 0.0;
            for (int k = 0; k < 3; ++k) s += KR.m[i][k] * K.m[j][k];
            Pu.m[i][j] += s;
        }
    }
    return mat6_symmetrize(Pu);
}

}  // namespace rpc
