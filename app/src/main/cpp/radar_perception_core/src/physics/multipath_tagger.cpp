/**
 * ========================================================================================
 * Stage 1B: Non-Destructive Multipath & Ghost Tagger Impl (`src/physics/multipath_tagger.cpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Tags every radar detection with a non-destructive `multipath_flag` and `clutter_hint`
 *   so downstream stages can suppress ghosts from track birth without deleting real
 *   side-by-side vehicles (unlike legacy destructive reflection filters).
 *
 * HOW IT WORKS (6 detectors + precedence rules):
 *   0. Bad geometry mask (near bumper / behind / extreme azimuth) + BPM TX2 phase-inversion
 *      elevation ghost check near integer folds of `bpm_unambiguous_vel_mps`.
 *   1. Azimuth sidelobe: same range & Doppler, dimmer by `>= sidelobe_min_dsnr_db`, wide dAz.
 *   2. Double-bounce: ghost at `~2*R` and `~2*vr` along the same azimuth ray.
 *   3. Trailing wake: dim bounce behind a strong close reflector.
 *   4. Mirror-wall: dynamic reflection mirrored across a detected left/right guardrail.
 *   5. Parallel-wall bounce: `vr ~ 0` alley bounce adjacent to a wall or static anchors.
 *   6. Beyond-structure suppression: dynamic returns inside `RPC_ZONE_BEYOND_STRUCTURE`.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/physics/multipath_tagger.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.physics`
 * ========================================================================================
 */

#include "multipath_tagger.hpp"
#include "tuning_params.hpp"
#include "../math/scalar_utils.hpp"

#include <cmath>

namespace rpc {

/**
 * Populates `out_multipath_flag[0..n-1]` and `out_clutter_hint[0..n-1]` for one frame.
 * Precedence: sidelobe overrides BPM ghost; double-bounce/wake/mirror/parallel-wall apply
 * only when the point is still `RPC_MULTIPATH_NONE`.
 */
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
    const PhysicsTuning& t = kTuning.physics;
    const double v_u = static_cast<double>(p.bpm_unambiguous_vel_mps);

    // 0) Near-bumper / out-of-FOV noise mask + 3-TX BPM-MIMO elevation phase-inversion ghost filter.
    // When BPM disambiguation mis-unwraps by +-k*15.18 m/s, TX2 phase flips 180 deg and throws
    // the ghost to extreme |elevation| (>= 19..27 deg).
    for (int32_t i = 0; i < n; ++i) {
        out_multipath_flag[i] = RPC_MULTIPATH_NONE;
        const double x = static_cast<double>(xr[i]);
        const double y = static_cast<double>(yr[i]);
        const double z = static_cast<double>(zr_up[i]);
        const double rr = static_cast<double>(range_m[i]);
        const double azd = static_cast<double>(az_deg[i]);

        out_clutter_hint[i] =
            (rr < t.bad_geom_min_range_m ||
             y < t.bad_geom_min_y_m ||
             std::fabs(azd) > t.bad_geom_max_abs_az_deg)
                ? RPC_CLUTTER_NOISE
                : RPC_CLUTTER_OBJECT;

        const double r3 = std::sqrt(x * x + y * y + z * z);
        const double ratio = clamp_d(std::fabs(z) / ((r3 > 1e-3) ? r3 : 1e-3), 0.0, 1.0);
        const double abs_elev_deg = std::asin(ratio) * kRadToDeg;

        const double wvr = static_cast<double>(world_vr[i]);
        const double k_fold = std::nearbyint(wvr / v_u);
        const bool near_bpm_fold = (std::fabs(k_fold) >= 1.0) &&
                                   (std::fabs(wvr - k_fold * v_u) <= t.bpm_fold_tol_mps);
        if (near_bpm_fold &&
            abs_elev_deg >= t.bpm_ghost_fold_elev_deg &&
            (y >= 10.0 || std::fabs(z) > 4.0)) {
            out_multipath_flag[i] = RPC_MULTIPATH_BPM_GHOST;
        }
    }

    // 1..3) Pairwise O(N^2) Sidelobe, Double-Bounce, Trailing Wake (N <= 256 -> <0.15 ms)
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
                const double dsnr = si - sj;  // >0 means source i is stronger than candidate ghost j
                const double daz = std::fabs(azi - azj);

                // 1) Azimuth sidelobe: same range & Doppler, dimmer by >= 10.5 dB, separated in angle
                if (!is_sl &&
                    dsnr >= static_cast<double>(p.sidelobe_min_dsnr_db) &&
                    daz > static_cast<double>(p.sidelobe_min_daz_deg) &&
                    std::fabs(ri - rj) < static_cast<double>(p.sidelobe_dr_m) &&
                    std::fabs(vi - vj) < static_cast<double>(p.sidelobe_dvr_mps)) {
                    is_sl = true;
                }

                // 2) Double-bounce: ghost sits at ~2*R_i and ~2*v_i along the same azimuth ray
                if (!is_db &&
                    ri >= t.double_bounce_min_r_m && ri <= t.double_bounce_max_r_m &&
                    dsnr >= static_cast<double>(p.double_bounce_min_dsnr_db) &&
                    daz < static_cast<double>(p.double_bounce_max_daz_deg) &&
                    std::fabs(rj - 2.0 * ri) < static_cast<double>(p.double_bounce_dr_m) &&
                    std::fabs(vj - 2.0 * vi) < static_cast<double>(p.double_bounce_dvr_mps)) {
                    is_db = true;
                }

                // 3) Trailing wake: dim road/underbody bounce behind a strong close reflector
                if (!is_wk && exj < 0.0 &&
                    ri >= t.wake_min_r_m &&
                    dsnr >= static_cast<double>(p.wake_min_dsnr_db) &&
                    daz < static_cast<double>(p.wake_max_daz_deg) &&
                    std::fabs(vi - vj) < t.wake_max_dvr_mps) {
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

        // 4) Mirror-wall ghost: dynamic target mirrored outside a detected lateral guardrail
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
                const bool beyond = is_r ? (xj > wx + t.mirror_beyond_wall_pad_m)
                                         : (xj < wx - t.mirror_beyond_wall_pad_m);
                if (!beyond) continue;

                const double yj = static_cast<double>(yr[j]);
                const double vj = static_cast<double>(vr[j]);
                const double sj = static_cast<double>(snr_db[j]);

                for (int32_t i = 0; i < n; ++i) {
                    const double xi = static_cast<double>(xr[i]);
                    const bool inside = is_r ? (xi < wx - t.mirror_inside_road_pad_m)
                                             : (xi > wx + t.mirror_inside_road_pad_m);
                    if (!inside) continue;
                    const double x_mir = 2.0 * wx - xi;
                    if (std::fabs(x_mir - xj) < t.mirror_max_dx_m &&
                        std::fabs(static_cast<double>(yr[i]) - yj) < t.mirror_max_dy_m &&
                        std::fabs(static_cast<double>(vr[i]) - vj) < t.mirror_max_dvr_mps &&
                        (static_cast<double>(snr_db[i]) - sj) >= t.mirror_min_dsnr_db) {
                        out_multipath_flag[j] = RPC_MULTIPATH_MIRROR_WALL;
                        break;
                    }
                }
            }
        }
    }

    // 5) Parallel-wall vr ~ 0 double-bounce (alley wall <-> ego body constant-length bounce)
    if (ego_spd >= t.pwall_min_ego_spd_mps && n > 0) {
        const bool has_lw = is_finite_f(left_guardrail_x);
        const bool has_rw = is_finite_f(right_guardrail_x);

        for (int32_t j = 0; j < n; ++j) {
            if (out_multipath_flag[j] != RPC_MULTIPATH_NONE) continue;
            const double xj = static_cast<double>(xr[j]);
            const double yj = static_cast<double>(yr[j]);
            const double vj = static_cast<double>(vr[j]);
            const double abs_wvr_j = std::fabs(static_cast<double>(world_vr[j]));
            if (yj < t.pwall_min_y_m || yj > t.pwall_max_y_m ||
                std::fabs(xj) < t.pwall_min_abs_x_m || std::fabs(xj) > t.pwall_max_abs_x_m ||
                std::fabs(vj) > t.pwall_max_abs_vr_mps || abs_wvr_j < t.pwall_min_abs_wvr_mps) {
                continue;
            }

            bool adj_wall = (on_static_wall[j] != 0);
            if (!adj_wall && has_lw && std::fabs(xj - static_cast<double>(left_guardrail_x)) <= t.pwall_wall_dist_m) {
                adj_wall = true;
            }
            if (!adj_wall && has_rw && std::fabs(xj - static_cast<double>(right_guardrail_x)) <= t.pwall_wall_dist_m) {
                adj_wall = true;
            }
            if (!adj_wall && n >= 2) {
                int32_t wall_nbrs = 0;
                for (int32_t i = 0; i < n; ++i) {
                    if (motion_class[i] == RPC_MOTION_STATIC &&
                        std::fabs(static_cast<double>(world_vr[i])) <= t.anchor_max_wvr_mps &&
                        static_cast<double>(range_m[i]) >= t.anchor_min_range_m &&
                        std::fabs(static_cast<double>(xr[i]) - xj) <= t.pwall_nbr_dx_m &&
                        std::fabs(static_cast<double>(yr[i]) - yj) <= t.pwall_nbr_dy_m) {
                        if (++wall_nbrs >= t.pwall_nbr_min_count) {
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

    // 6) Behind-wall / behind-building dynamic multipath suppression
    // Preserve bright near-road moving vehicles/pedestrians passing alongside parked-car walls;
    // suppress dim reflections (< beyond_struct_max_snr_db) or far off-road ghosts (|x| > beyond_struct_far_abs_x_m).
    for (int32_t i = 0; i < n; ++i) {
        if (out_multipath_flag[i] == RPC_MULTIPATH_NONE &&
            motion_class[i] == RPC_MOTION_DYNAMIC &&
            scene_zone[i] == RPC_ZONE_BEYOND_STRUCTURE &&
            (static_cast<double>(excess_snr[i]) < t.beyond_struct_max_snr_db ||
             std::fabs(static_cast<double>(xr[i])) > t.beyond_struct_far_abs_x_m)) {
            out_multipath_flag[i] = RPC_MULTIPATH_MIRROR_WALL;
        }
        if (out_multipath_flag[i] != RPC_MULTIPATH_NONE) {
            out_clutter_hint[i] = RPC_CLUTTER_MULTIPATH;
        }
    }
}

}  // namespace rpc
