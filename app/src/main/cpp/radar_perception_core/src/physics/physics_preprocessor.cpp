/**
 * ========================================================================================
 * Stage 1A: Point Physics Preprocessor Impl (`src/physics/physics_preprocessor.cpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Computes per-point polar kinematics, CFAR/azimuth-compensated Excess SNR, elevation
 *   Z-trust weight, lever-arm compensated `world_vr`, adaptive motion classification
 *   (`STATIC`, `DYNAMIC`, `JITTER_AMBIGUOUS`), cluster-level Doppler FFT-leakage static
 *   veto, and then invokes Stage 1B `tag_multipath_artifacts()`.
 *
 * HOW IT WORKS:
 *   1. Shifts ego velocity `(vx, vy, yaw_rate)` to the bumper mount lever arm `(mount_x, mount_y)`.
 *   2. Computes `world_vr = vr + v_sens_x*sin(az) + v_sens_y*cos(az)` (0 m/s for static scene).
 *   3. Gates motion using tighter thresholds at standstill and yaw/speed-scaled thresholds moving.
 *   4. Cross-checks the 50 ms warped DOGMa static prior and structural zone prior to demote
 *      BPM-aliased or facade-breakout wall hits back to `STATIC`.
 *   5. Demotes weak `+-1..2 m/s` Doppler FFT-leakage tails adjacent to bright static anchors.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/physics/physics_preprocessor.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.physics`
 * ========================================================================================
 */

#include "physics_preprocessor.hpp"
#include "multipath_tagger.hpp"
#include "tuning_params.hpp"
#include "../grid/grid_constants.hpp"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>

namespace rpc {

/**
 * Annotates up to `RPC_MAX_POINTS` raw radar detections into `out` (zero heap allocation).
 * Expects `zr_up` already sign-corrected to +Z up. Prior grid pointers may be nullptr on frame 0.
 */
void PointPhysicsPreprocessor::process(
    int32_t num_points,
    const float* xr,
    const float* yr,
    const float* zr_up,
    const float* vr,
    const float* snr_db,
    const RpcEgoState& ego,
    float left_guardrail_x,
    float right_guardrail_x,
    const uint8_t* static_occ_prior,
    const uint8_t* zone_grid_prior,
    PointAnnotationsBuf& out
) const {
    const PhysicsTuning& t = kTuning.physics;
    const int32_t n = (num_points > RPC_MAX_POINTS) ? RPC_MAX_POINTS : ((num_points < 0) ? 0 : num_points);
    out.count = n;
    if (n == 0) return;

    const RpcProfile& p = profile_.raw();
    // Lever-arm compensated sensor translational velocity in sensor axes:
    //   v_sens_x = vx_ego - omega_z * y_mount  (left turn CCW+ moves front bumper left = -X)
    const double v_sens_x = static_cast<double>(ego.vx_right_mps) -
                            static_cast<double>(ego.yaw_rate_radps) * static_cast<double>(p.mount_y_fwd_m);
    const double v_sens_y = static_cast<double>(ego.vy_fwd_mps) +
                            static_cast<double>(ego.yaw_rate_radps) * static_cast<double>(p.mount_x_right_m);
    const double ego_spd = std::hypot(static_cast<double>(ego.vx_right_mps), static_cast<double>(ego.vy_fwd_mps));
    const double base_gate = std::max(static_cast<double>(p.moving_world_vr_static_gate_mps), t.moving_base_gate_min_mps);
    const double v_u = static_cast<double>(p.bpm_unambiguous_vel_mps);

    for (int32_t i = 0; i < n; ++i) {
        const double x = static_cast<double>(xr[i]);
        const double y = static_cast<double>(yr[i]);
        const double v = static_cast<double>(vr[i]);
        const double s = static_cast<double>(snr_db[i]);

        const double rr = std::hypot(x, y);
        const double az_rad = std::atan2(x, (y > 1e-3) ? y : 1e-3);
        const double az_deg = az_rad * kRadToDeg;
        const double sin_th = std::sin(az_rad);
        const double cos_th = std::cos(az_rad);

        const double ex_snr = profile_.compute_excess_snr_db(s, rr, az_deg);
        const double z_tw = profile_.compute_z_trust_weight(rr);
        const double wvr = v + v_sens_x * sin_th + v_sens_y * cos_th;
        const double abs_wvr = std::fabs(wvr);

        // Adaptive standstill vs. moving residual motion gate
        uint8_t mot = RPC_MOTION_STATIC;
        if (ego.is_standstill != 0) {
            const double dyn_thresh = static_cast<double>(p.static_doppler_floor_mps);
            const double amb_thresh = dyn_thresh * t.standstill_amb_ratio;
            if (abs_wvr > dyn_thresh) {
                mot = RPC_MOTION_DYNAMIC;
            } else if (abs_wvr > amb_thresh) {
                mot = RPC_MOTION_JITTER_AMBIGUOUS;
            }
        } else {
            const double dyn_thresh = std::max(
                base_gate,
                t.moving_gate_base_mps +
                    t.moving_gate_lat_speed_gain * ego_spd * std::fabs(sin_th) +
                    t.moving_gate_yaw_gain * std::fabs(static_cast<double>(ego.yaw_rate_radps))
            );
            if (abs_wvr > dyn_thresh) {
                mot = RPC_MOTION_DYNAMIC;
            }
        }

        // Lookup flat-array DOGMa static prior & 50 ms warped structural zone prior
        const int g_ix = static_cast<int>(std::floor((x - kGridXMin) / kGridCellSize));
        const int g_iy = static_cast<int>(std::floor((y - kGridYMin) / kGridCellSize));
        const bool in_g = (g_ix >= 0 && g_ix < RPC_GRID_NX && g_iy >= 0 && g_iy < RPC_GRID_NY);

        uint8_t on_wall = 0;
        if (static_occ_prior != nullptr && in_g) {
            on_wall = static_occ_prior[g_iy * RPC_GRID_NX + g_ix];
            if (on_wall != 0) {
                const double k_fold = std::nearbyint(wvr / v_u);
                const bool is_bpm_fold = (std::fabs(k_fold) >= 1.0) &&
                                         (std::fabs(wvr - k_fold * v_u) <= t.bpm_fold_tol_mps);
                if (is_bpm_fold ||
                    abs_wvr <= t.static_wall_demote_wvr_mps ||
                    (ego.is_standstill != 0 && abs_wvr >= t.static_wall_standstill_hi_wvr_mps)) {
                    mot = RPC_MOTION_STATIC;
                }
            }
        }

        // Facade breakout guard on confirmed wall/building boundary cells
        uint8_t szone = RPC_ZONE_DRIVABLE_ROAD;
        if (zone_grid_prior != nullptr && in_g) {
            szone = zone_grid_prior[g_iy * RPC_GRID_NX + g_ix];
            if (szone == RPC_ZONE_ROAD_BOUNDARY && mot == RPC_MOTION_DYNAMIC && abs_wvr <= t.facade_demote_wvr_mps) {
                mot = RPC_MOTION_STATIC;
            }
        }

        out.range_m[i] = static_cast<float>(rr);
        out.azimuth_rad[i] = static_cast<float>(az_rad);
        out.azimuth_deg[i] = static_cast<float>(az_deg);
        out.world_vr_mps[i] = static_cast<float>(wvr);
        out.excess_snr_db[i] = static_cast<float>(ex_snr);
        out.z_trust_weight[i] = static_cast<float>(z_tw);
        out.motion_class[i] = mot;
        out.assigned_track_id[i] = -1;
        out.scene_zone[i] = szone;
        out.on_static_wall[i] = on_wall;
    }

    // Cluster-level static veto: demotes +-1..2 m/s Doppler FFT leakage tails around bright parked cars
    if (n >= 2) {
        uint8_t is_anchor[RPC_MAX_POINTS];
        int32_t anchor_count = 0;
        for (int32_t i = 0; i < n; ++i) {
            const bool a = (out.motion_class[i] == RPC_MOTION_STATIC) &&
                           (std::fabs(static_cast<double>(out.world_vr_mps[i])) <= t.anchor_max_wvr_mps) &&
                           (static_cast<double>(out.range_m[i]) >= t.anchor_min_range_m) &&
                           (static_cast<double>(snr_db[i]) >= t.anchor_min_snr_db);
            is_anchor[i] = a ? 1 : 0;
            if (a) ++anchor_count;
        }
        if (anchor_count > 0) {
            const double rad_sq = t.anchor_radius_m * t.anchor_radius_m;
            for (int32_t j = 0; j < n; ++j) {
                if (out.motion_class[j] != RPC_MOTION_DYNAMIC) continue;
                if (std::fabs(static_cast<double>(out.world_vr_mps[j])) > t.fft_leak_max_wvr_mps) continue;
                const double xj = static_cast<double>(xr[j]);
                const double yj = static_cast<double>(yr[j]);
                const double sj = static_cast<double>(snr_db[j]);

                int32_t near_cnt = 0;
                bool stronger = false;
                for (int32_t i = 0; i < n; ++i) {
                    if (!is_anchor[i]) continue;
                    const double dx = static_cast<double>(xr[i]) - xj;
                    const double dy = static_cast<double>(yr[i]) - yj;
                    if (dx * dx + dy * dy <= rad_sq) {
                        ++near_cnt;
                        const double si = static_cast<double>(snr_db[i]);
                        if (si >= t.anchor_strong_snr_db && (si - sj) >= t.anchor_strong_dsnr_db) {
                            stronger = true;
                        }
                        if (near_cnt >= t.fft_leak_min_anchors || stronger) break;
                    }
                }
                if (near_cnt >= t.fft_leak_min_anchors || stronger) {
                    out.motion_class[j] = RPC_MOTION_STATIC;
                }
            }
        }
    }

    // Stage 1B: Non-destructive geometric multipath tagger
    tag_multipath_artifacts(
        n, xr, yr, zr_up, vr, snr_db,
        out.range_m, out.azimuth_deg, out.world_vr_mps, out.excess_snr_db,
        out.motion_class, out.on_static_wall, out.scene_zone,
        ego_spd, left_guardrail_x, right_guardrail_x, profile_,
        out.multipath_flag, out.clutter_hint
    );
}

}  // namespace rpc
