#pragma once

/**
 * ========================================================================================
 * Shared Scalar Math & Geometry Utilities (`src/math/scalar_utils.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Centralizes inline scalar math constants, clamping, angle wrapping, numerically stable
 *   sigmoid, finiteness guards, C1 road-centerline curve evaluation, ego-frame warping,
 *   and Python-compatible IEEE round-half-to-even (`rint_to_int`) helpers.
 *
 * HOW IT WORKS:
 *   - `corridor_center_x()` switches from parabolic (`-0.5 * k * y^2`) to tangent-linear
 *     beyond `y_ref = 30.0 m` so curvature estimates never blow up at 80 m range.
 *   - `warp_xy_forward()` applies exact SE(2) rigid transform from previous sensor frame
 *     to current frame using precomputed `(dx, dy, cos_dyaw, sin_dyaw)`.
 *   - `rint_to_int()` uses `std::nearbyint()` to match NumPy `np.rint()` bit-for-bit.
 *
 * PYTHON MIRROR: Shared helpers across `tools/radar_perception_core/`
 * ========================================================================================
 */

#include <cmath>
#include <cstdint>

namespace rpc {

constexpr double kPi = 3.14159265358979323846;
constexpr double kTwoPi = 2.0 * kPi;
constexpr double kDegToRad = kPi / 180.0;
constexpr double kRadToDeg = 180.0 / kPi;

inline double clamp_d(double v, double lo, double hi) {
    return (v < lo) ? lo : ((v > hi) ? hi : v);
}

inline float clamp_f(float v, float lo, float hi) {
    return (v < lo) ? lo : ((v > hi) ? hi : v);
}

inline int clamp_i(int v, int lo, int hi) {
    return (v < lo) ? lo : ((v > hi) ? hi : v);
}

inline double wrap_angle(double a) {
    double r = std::fmod(a + kPi, kTwoPi);
    if (r < 0.0) {
        r += kTwoPi;
    }
    return r - kPi;
}

inline double sigmoid(double x) {
    if (x >= 0.0) {
        double z = std::exp(-((x < 30.0) ? x : 30.0));
        return 1.0 / (1.0 + z);
    }
    double z = std::exp((x > -30.0) ? x : -30.0);
    return z / (1.0 + z);
}

inline bool is_finite_f(float v) {
    return std::isfinite(v) != 0;
}

inline bool is_finite_d(double v) {
    return std::isfinite(v) != 0;
}

/**
 * C1-continuous road centerline lateral offset x_c(y) for curvature `kappa` (1/m):
 * parabolic up to y_ref = 30.0 m, then tangent-linear beyond 30.0 m to prevent far-range y^2 blow-up.
 */
inline double corridor_center_x(double kappa, double y_m) {
    constexpr double kYRef = 30.0;
    if (y_m <= kYRef) {
        return -0.5 * kappa * (y_m * y_m);
    }
    return -0.5 * kappa * (kYRef * kYRef) - kappa * kYRef * (y_m - kYRef);
}

/** Forward sensor-frame ego warp of a stationary world point (old frame -> new frame). */
inline void warp_xy_forward(
    double x_old,
    double y_old,
    double dx,
    double dy,
    double cos_dyaw,
    double sin_dyaw,
    double& x_new,
    double& y_new
) {
    const double rx = x_old - dx;
    const double ry = y_old - dy;
    x_new = rx * cos_dyaw + ry * sin_dyaw;
    y_new = -rx * sin_dyaw + ry * cos_dyaw;
}

/** Matches Python np.rint() / IEEE round-half-to-even for exact grid index parity. */
inline int rint_to_int(double v) {
    return static_cast<int>(std::nearbyint(v));
}

}  // namespace rpc
