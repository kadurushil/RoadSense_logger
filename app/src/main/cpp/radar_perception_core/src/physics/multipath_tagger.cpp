#include "multipath_tagger.hpp"
#include "../math/scalar_utils.hpp"

#include <cmath>

namespace rpc {

void tag_multipath_artifacts(
    int32_t n,
    const float* xr,
    const float* yr,
    const float* zr_up,
    const float* vr,
    const float* snr_db,
    const float* range_m,
    const float* az_deg,
    const float* world_vr,
    const float* excess_snr,
    const uint8_t* motion_class,
    const uint8_t* on_static_wall,
    const uint8_t* scene_zone,
    double ego_spd,
    float left_guardrail_x,
    float right_guardrail_x,
    const SensorProfile& profile,
    uint8_t* out_multipath_flag,
    uint8_t* out_clutter_hint
) {
    const RpcProfile& p = profile.raw();
    const double v_u = static_cast<double>(p.bpm_unambiguous_vel_mps);

    // 0) Near-bumper / out-of-FOV noise + 3-TX BPM-MIMO elevation phase-inversion ghost filter
    for (int32_t i = 0; i < n; ++i) {
        out_multipath_flag[i] = RPC_MULTIPATH_NONE;
        const double x = static_cast<double>(xr[i]);
        const double y = static_cast<double>(yr[i]);
        const double z = static_cast<double>(zr_up[i]);
        const double rr = static_cast<double>(range_m[i]);
        const double azd = static_cast<double>(az_deg[i]);

        out_clutter_hint[i] =
            (rr < 1.35 || y < 1.0 || std::fabs(azd) > 62.0) ? RPC_CLUTTER_NOISE : RPC_CLUTTER_OBJECT;

        const double r3 = std::sqrt(x * x + y * y + z * z);
        const double ratio = clamp_d(std::fabs(z) / ((r3 > 1e-3) ? r3 : 1e-3), 0.0, 1.0);
        const double abs_elev_deg = std::asin(ratio) * kRadToDeg;

        const double wvr = static_cast<double>(world_vr[i]);
        const double k_fold = std::nearbyint(wvr / v_u);
        const bool near_bpm_fold = (std::fabs(k_fold) >= 1.0) && (std::fabs(wvr - k_fold * v_u) <= 3.5);
        if ((near_bpm_fold && abs_elev_deg >= 19.0) ||
            (abs_elev_deg >= 27.0 && (z < -5.5 || z > 6.5))) {
            out_multipath_flag[i] = RPC_MULTIPATH_BPM_GHOST;
        }
    }

    // 1..3) Pairwise Sidelobe, Double-Bounce, Trailing Wake
    if (n >= 2) {
        for (int32_t j = 0; j < n; ++j) {
            const double rj = static_cast<double>(range_m[j]);
            const double vj = static_cast<double>(vr[j]);
            const double azj = static_cast<double>(az_deg[j]);
            const double sj = static_cast<double>(snr_db[j]);
            const double exj = static_cast<double>(excess_snr[j]);

            bool is_sl = false;
            bool is_db = false;
            bool is_wk = false;

            for (int32_t i = 0; i < n; ++i) {
                if (i == j) continue;
                const double ri = static_cast<double>(range_m[i]);
                const double vi = static_cast<double>(vr[i]);
                const double azi = static_cast<double>(az_deg[i]);
                const double si = static_cast<double>(snr_db[i]);
                const double dsnr = si - sj;
                const double daz = std::fabs(azi - azj);

                // 1) Azimuth sidelobe
                if (!is_sl &&
                    dsnr >= static_cast<double>(p.sidelobe_min_dsnr_db) &&
                    daz > static_cast<double>(p.sidelobe_min_daz_deg) &&
                    std::fabs(ri - rj) < static_cast<double>(p.sidelobe_dr_m) &&
                    std::fabs(vi - vj) < static_cast<double>(p.sidelobe_dvr_mps)) {
                    is_sl = true;
                }

                // 2) Double-bounce
                if (!is_db &&
                    ri >= 2.5 && ri <= 35.0 &&
                    dsnr >= static_cast<double>(p.double_bounce_min_dsnr_db) &&
                    daz < static_cast<double>(p.double_bounce_max_daz_deg) &&
                    std::fabs(rj - 2.0 * ri) < static_cast<double>(p.double_bounce_dr_m) &&
                    std::fabs(vj - 2.0 * vi) < static_cast<double>(p.double_bounce_dvr_mps)) {
                    is_db = true;
                }

                // 3) Trailing wake
                if (!is_wk && exj < 0.0 &&
                    ri >= 3.0 &&
                    dsnr >= static_cast<double>(p.wake_min_dsnr_db) &&
                    daz < static_cast<double>(p.wake_max_daz_deg) &&
                    std::fabs(vi - vj) < 0.55) {
                    const double r_behind = rj - ri;
                    if (r_behind >= static_cast<double>(p.wake_behind_min_m) &&
                        r_behind <= static_cast<double>(p.wake_behind_max_m)) {
                        is_wk = true;
                    }
                }
            }

            // Preserve exact Python precedence: Sidelobe overrides BPM; Double-Bounce & Wake only if NONE
            if (is_sl) {
                out_multipath_flag[j] = RPC_MULTIPATH_SIDELOBE;
            } else if (out_multipath_flag[j] == RPC_MULTIPATH_NONE && is_db) {
                out_multipath_flag[j] = RPC_MULTIPATH_DOUBLE_BOUNCE;
            } else if (out_multipath_flag[j] == RPC_MULTIPATH_NONE && is_wk) {
                out_multipath_flag[j] = RPC_MULTIPATH_WAKE;
            }
        }

        // 4) Mirror-wall ghost outside detected lateral guardrail
        const float wall_xs[2] = {left_guardrail_x, right_guardrail_x};
        const bool wall_is_right[2] = {false, true};
        for (int w_idx = 0; w_idx < 2; ++w_idx) {
            if (!is_finite_f(wall_xs[w_idx])) continue;
            const double wx = static_cast<double>(wall_xs[w_idx]);
            const bool is_r = wall_is_right[w_idx];

            for (int32_t j = 0; j < n; ++j) {
                if (out_multipath_flag[j] != RPC_MULTIPATH_NONE) continue;
                if (motion_class[j] != RPC_MOTION_DYNAMIC) continue;
                const double xj = static_cast<double>(xr[j]);
                const bool beyond = is_r ? (xj > wx + 0.6) : (xj < wx - 0.6);
                if (!beyond) continue;

                const double yj = static_cast<double>(yr[j]);
                const double vj = static_cast<double>(vr[j]);
                const double sj = static_cast<double>(snr_db[j]);

                for (int32_t i = 0; i < n; ++i) {
                    const double xi = static_cast<double>(xr[i]);
                    const bool inside = is_r ? (xi < wx - 0.3) : (xi > wx + 0.3);
                    if (!inside) continue;
                    const double x_mir = 2.0 * wx - xi;
                    if (std::fabs(x_mir - xj) < 1.8 &&
                        std::fabs(static_cast<double>(yr[i]) - yj) < 2.2 &&
                        std::fabs(static_cast<double>(vr[i]) - vj) < 0.9 &&
                        (static_cast<double>(snr_db[i]) - sj) >= 3.0) {
                        out_multipath_flag[j] = RPC_MULTIPATH_MIRROR_WALL;
                        break;
                    }
                }
            }
        }
    }

    // 5) Parallel-wall vr ~ 0 double-bounce filter
    if (ego_spd >= 2.0 && n > 0) {
        const bool has_lw = is_finite_f(left_guardrail_x);
        const bool has_rw = is_finite_f(right_guardrail_x);

        for (int32_t j = 0; j < n; ++j) {
            if (out_multipath_flag[j] != RPC_MULTIPATH_NONE) continue;
            const double xj = static_cast<double>(xr[j]);
            const double yj = static_cast<double>(yr[j]);
            const double vj = static_cast<double>(vr[j]);
            const double abs_wvr_j = std::fabs(static_cast<double>(world_vr[j]));
            if (yj < 1.2 || yj > 10.5 ||
                std::fabs(xj) < 1.2 || std::fabs(xj) > 6.0 ||
                std::fabs(vj) > 1.15 || abs_wvr_j < 1.6) {
                continue;
            }

            bool adj_wall = (on_static_wall[j] != 0);
            if (!adj_wall && has_lw && std::fabs(xj - static_cast<double>(left_guardrail_x)) <= 2.2) {
                adj_wall = true;
            }
            if (!adj_wall && has_rw && std::fabs(xj - static_cast<double>(right_guardrail_x)) <= 2.2) {
                adj_wall = true;
            }
            if (!adj_wall && n >= 2) {
                int32_t wall_nbrs = 0;
                for (int32_t i = 0; i < n; ++i) {
                    if (motion_class[i] == RPC_MOTION_STATIC &&
                        std::fabs(static_cast<double>(world_vr[i])) <= 0.72 &&
                        static_cast<double>(range_m[i]) >= 1.5 &&
                        std::fabs(static_cast<double>(xr[i]) - xj) <= 1.6 &&
                        std::fabs(static_cast<double>(yr[i]) - yj) <= 2.2) {
                        if (++wall_nbrs >= 2) {
                            adj_wall = true;
                            break;
                        }
                    }
                }
            }
            if (adj_wall) {
                out_multipath_flag[j] = RPC_MULTIPATH_PARALLEL_WALL_BOUNCE;
            }
        }
    }

    // 6) Plan #132B: Behind-wall / behind-building dynamic multipath suppression
    for (int32_t i = 0; i < n; ++i) {
        if (out_multipath_flag[i] == RPC_MULTIPATH_NONE &&
            motion_class[i] == RPC_MOTION_DYNAMIC &&
            scene_zone[i] == RPC_ZONE_BEYOND_STRUCTURE) {
            out_multipath_flag[i] = RPC_MULTIPATH_MIRROR_WALL;
        }
        if (out_multipath_flag[i] != RPC_MULTIPATH_NONE) {
            out_clutter_hint[i] = RPC_CLUTTER_MULTIPATH;
        }
    }
}

}  // namespace rpc
