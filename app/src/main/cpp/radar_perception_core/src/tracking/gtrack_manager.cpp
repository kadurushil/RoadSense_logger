/**
 * ========================================================================================
 * Stage 2B: GTRACK Dynamic Multi-Target Tracker Impl (`src/tracking/gtrack_manager.cpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Manages up to 64 dynamic IMM-EKF track slots (`D1..9998`) using direct polar
 *   Mahalanobis point-to-track allocation before DBSCAN, range-rate vs. Doppler sidelobe
 *   rejection, Bayesian existence lifecycle, duplicate merging, VRU handoffs, and Stage 6B
 *   DOGMa static-dominance pruning.
 *
 * HOW IT WORKS (7-step per-frame tick):
 *   1. Predict all active tracks with exact SE(2) ego compensation & sort by priority.
 *   2. Allocate non-multipath dynamic points to tracks via 3-DOF polar Mahalanobis gate
 *      (with reverse singly-linked lists so zero heap allocation occurs).
 *   3. Update hit tracks (linear-SNR weighted polar centroid, spike-clamped lateral vel,
 *      angle-FFT sidelobe kill, extent EMA, confirmation guard, stop handoff) or coast misses.
 *   4. Merge overlapping duplicate dynamic tracks (retains confirmed/higher-hit ID).
 *   5. Cluster remaining unallocated dynamic points via `run_polar_dbscan_2d()` -> tentative birth.
 *   6. Accept cross-cell zero-Doppler VRU promotion seeds from `StaticObjectTracker`.
 *   6B. Prune dynamic tracks dominated by DOGMa walls/buildings/parked objects.
 *   7. Emit sensor-relative `RpcTrackOutput` snapshots for active & coasted tracks.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/tracking/gtrack_manager.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.gtrack`, `kTuning.imm`
 * ========================================================================================
 */

#include "gtrack_manager.hpp"
#include "static_arbitration.hpp"
#include "tuning_params.hpp"
#include "../grid/grid_constants.hpp"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>

namespace rpc {

GtrackDynamicTracker::GtrackDynamicTracker(const SensorProfile& profile)
    : profile_(profile) {
    reset();
}

/** Deactivates all 64 dynamic track slots and resets ID generator to `RPC_DYNAMIC_TID_START` (1). */
void GtrackDynamicTracker::reset() {
    for (int i = 0; i < RPC_MAX_DYNAMIC_TRACKS; ++i) {
        slots_[i].active = false;
    }
    next_tid_ = RPC_DYNAMIC_TID_START;
}

/**
 * Allocates the first free slot, initializes its 6D IMM-EKF at `(px, py, vx, vy)`, and seeds
 * birth anchors & range-rate trackers. Returns nullptr if all 64 slots are occupied.
 */
GtrackDynamicTracker::DynamicSlot* GtrackDynamicTracker::spawn_track(
    double px,
    double py,
    double vx,
    double vy,
    double major,
    double minor,
    double excess_snr,
    int32_t num_pts,
    bool from_promotion,
    double vr_birth
) {
    DynamicSlot* free_slot = nullptr;
    for (int i = 0; i < RPC_MAX_DYNAMIC_TRACKS; ++i) {
        if (!slots_[i].active) {
            free_slot = &slots_[i];
            break;
        }
    }
    if (free_slot == nullptr) return nullptr;

    const int32_t tid = next_tid_++;
    if (next_tid_ >= 9999) next_tid_ = RPC_DYNAMIC_TID_START;

    free_slot->active = true;
    free_slot->tid = tid;
    free_slot->state = RPC_TRACK_STATE_TENTATIVE;
    imm_ekf_init(free_slot->imm, px, py, vx, vy);
    free_slot->log_odds_exist = from_promotion ? 0.6 : 0.0;
    free_slot->birth_x_warped = px;
    free_slot->birth_y_warped = py;
    free_slot->max_world_disp_m = from_promotion ? 1.2 : 0.0;
    free_slot->major_size = std::max(major, 1.2);
    free_slot->minor_size = std::max(minor, 0.9);
    free_slot->orientation_deg = (std::hypot(vx, vy) > 0.5) ? (std::atan2(vx, vy) * kRadToDeg) : 0.0;
    free_slot->excess_snr_ema = excess_snr;
    free_slot->age = 1;
    free_slot->hits = from_promotion ? 2 : 1;
    free_slot->misses = 0;
    free_slot->last_num_pts = num_pts;
    free_slot->prev_meas_r = from_promotion ? -1.0 : std::hypot(px, py);
    free_slot->prev_meas_vr = vr_birth;
    free_slot->steps_since_hit = 0;
    free_slot->cum_dr_meas = 0.0;
    free_slot->cum_dr_dop = 0.0;
    free_slot->dop_cons_dur_s = 0.0;
    free_slot->is_promoted_crossing = from_promotion;
    free_slot->stationary_streak = 0;
    free_slot->promoted_no_dyn_streak = 0;
    return free_slot;
}

/**
 * Runs one full Stage 2B dynamic tracking tick (predict -> allocate -> update/coast -> merge
 * -> DBSCAN birth -> VRU promotions -> Stage 6B static dominance prune -> emit snapshots).
 */
void GtrackDynamicTracker::update(
    int32_t num_points,
    const float* xr,
    const float* yr,
    const float* vr,
    const float* snr_db,
    PointAnnotationsBuf& annotations,
    const RpcEgoState& ego,
    float dt_s,
    const StaticPromotion* promotions,
    int32_t num_promotions,
    const RoadCorridorBuf* road_corridor,
    RpcTrackOutput* out_dynamic_tracks,
    int32_t& out_num_dynamic_tracks,
    const RpcTrackOutput* static_tracks,
    int32_t num_static_tracks,
    const float* occ_log_odds,
    const float* occ_hits,
    const uint8_t* occ_cell_class
) {
    const GtrackTuning& t = kTuning.gtrack;
    const ImmEkfTuning& im = kTuning.imm;

    out_num_dynamic_tracks = 0;
    const double dt = clamp_d(static_cast<double>(dt_s), 0.005, 0.25);
    const int32_t n = (num_points > RPC_MAX_POINTS) ? RPC_MAX_POINTS : ((num_points < 0) ? 0 : num_points);

    // 1. Predict all active tracks with exact ego compensation & warp birth anchors
    DynamicSlot* active_slots[RPC_MAX_DYNAMIC_TRACKS];
    int32_t n_active = 0;
    const double cos_dyaw = std::cos(static_cast<double>(ego.delta_yaw_rad));
    const double sin_dyaw = std::sin(static_cast<double>(ego.delta_yaw_rad));

    for (int i = 0; i < RPC_MAX_DYNAMIC_TRACKS; ++i) {
        if (!slots_[i].active) continue;
        imm_ekf_predict(slots_[i].imm, dt, ego);
        if (ego.is_standstill == 0) {
            warp_xy_forward(
                slots_[i].birth_x_warped, slots_[i].birth_y_warped,
                static_cast<double>(ego.delta_x_m), static_cast<double>(ego.delta_y_m),
                cos_dyaw, sin_dyaw,
                slots_[i].birth_x_warped, slots_[i].birth_y_warped
            );
        }
        active_slots[n_active++] = &slots_[i];
    }

    // Priority order: Confirmed/Coasted first, then age desc, then hits desc
    std::stable_sort(active_slots, active_slots + n_active, [](const DynamicSlot* a, const DynamicSlot* b) {
        const int pa = (a->state == RPC_TRACK_STATE_CONFIRMED || a->state == RPC_TRACK_STATE_COASTED) ? 1 : 0;
        const int pb = (b->state == RPC_TRACK_STATE_CONFIRMED || b->state == RPC_TRACK_STATE_COASTED) ? 1 : 0;
        if (pa != pb) return pa > pb;
        if (a->age != b->age) return a->age > b->age;
        return a->hits > b->hits;
    });

    const RpcProfile& p = profile_.raw();
    const double v_sens_x = static_cast<double>(ego.vx_right_mps) -
                            static_cast<double>(ego.yaw_rate_radps) * static_cast<double>(p.mount_y_fwd_m);
    const double v_sens_y = static_cast<double>(ego.vy_fwd_mps) +
                            static_cast<double>(ego.yaw_rate_radps) * static_cast<double>(p.mount_x_right_m);

    // 2. Collect eligible dynamic non-multipath, non-noise points & allocate via 3-DOF polar Mahalanobis
    int32_t dyn_indices[RPC_MAX_POINTS];
    int32_t n_dyn = 0;
    for (int32_t i = 0; i < n; ++i) {
        if (annotations.motion_class[i] == RPC_MOTION_DYNAMIC &&
            annotations.multipath_flag[i] == RPC_MULTIPATH_NONE &&
            annotations.clutter_hint[i] != RPC_CLUTTER_NOISE) {
            dyn_indices[n_dyn++] = i;
        }
    }

    uint8_t pt_claimed[RPC_MAX_POINTS]{};
    for (int32_t i = 0; i < n_active; ++i) slot_pt_head_[i] = -1;

    if (n_dyn > 0 && n_active > 0) {
        int32_t best_slot_for_pt[RPC_MAX_POINTS];
        double best_cost_for_pt[RPC_MAX_POINTS];
        for (int32_t k = 0; k < n_dyn; ++k) {
            best_slot_for_pt[k] = -1;
            best_cost_for_pt[k] = std::numeric_limits<double>::infinity();
        }

        for (int32_t s_i = 0; s_i < n_active; ++s_i) {
            DynamicSlot* slot = active_slots[s_i];
            const bool is_conf = (slot->state == RPC_TRACK_STATE_CONFIRMED || slot->state == RPC_TRACK_STATE_COASTED);
            Vec3 h_pred;
            Mat3x6 H;
            imm_ekf_polar_h_and_H(slot->imm.x_fused, v_sens_x, v_sens_y, h_pred, H);
            const double pr = h_pred.v[0];
            const double pth = h_pred.v[1];
            const double pvr = h_pred.v[2];
            if (pr < t.alloc_min_range_m || pr > t.alloc_max_range_m) continue;

            double var_r, var_th, var_vr;
            profile_.polar_measurement_variances(pr, pth, slot->excess_snr_ema, var_r, var_th, var_vr);
            const double ext_r = 0.5 * slot->major_size;
            const double ext_th = std::atan2(0.5 * std::max(slot->minor_size, 1.2), std::max(pr, 2.0));
            Mat3 R_gate{};
            R_gate.m[0][0] = var_r + ext_r * ext_r;
            R_gate.m[1][1] = var_th + ext_th * ext_th;
            R_gate.m[2][2] = var_vr + t.alloc_vr_var_pad;

            Mat3 S = mat3_innovation_cov(H, slot->imm.P_fused, R_gate, 1e-5);
            Mat3 S_inv{};
            double det_S = 0.0;
            if (!mat3_inv(S, S_inv, det_S)) continue;

            const double chi2_lim = is_conf ? t.chi2_lim_confirmed : t.chi2_lim_tentative;
            const double max_dr = is_conf ? t.max_dr_confirmed_m : t.max_dr_tentative_m;
            const double max_dth = std::max(
                t.max_dth_min_deg * kDegToRad,
                std::atan2(is_conf ? t.max_dth_lat_confirmed_m : t.max_dth_lat_tentative_m, std::max(pr, 2.0))
            );
            const double max_dvr = is_conf ? t.max_dvr_confirmed_mps : t.max_dvr_tentative_mps;
            const double priority_bias = is_conf ? 0.0 : t.tentative_priority_bias;

            for (int32_t k = 0; k < n_dyn; ++k) {
                const int32_t gi = dyn_indices[k];
                const double dr = static_cast<double>(annotations.range_m[gi]) - pr;
                if (std::fabs(dr) > max_dr) continue;
                const double dth = wrap_angle(static_cast<double>(annotations.azimuth_rad[gi]) - pth);
                if (std::fabs(dth) > max_dth) continue;
                const double dvr = static_cast<double>(vr[gi]) - pvr;
                if (std::fabs(dvr) > max_dvr) continue;

                const Vec3 innov{{dr, dth, dvr}};
                const double m2 = mat3_quad_form(innov, S_inv);
                if (m2 <= chi2_lim) {
                    const double cost = m2 + priority_bias;
                    if (cost < best_cost_for_pt[k]) {
                        best_cost_for_pt[k] = cost;
                        best_slot_for_pt[k] = s_i;
                    }
                }
            }
        }

        // Build per-slot singly-linked lists in reverse order so traversal is ascending
        for (int32_t k = n_dyn - 1; k >= 0; --k) {
            const int32_t s_i = best_slot_for_pt[k];
            if (s_i >= 0) {
                pt_claimed[k] = 1;
                dyn_pt_next_[k] = slot_pt_head_[s_i];
                slot_pt_head_[s_i] = k;
            }
        }
    }

    // 3. Update allocated tracks & coast missed tracks
    int32_t alloc_pts[RPC_MAX_POINTS];
    for (int32_t s_i = 0; s_i < n_active; ++s_i) {
        DynamicSlot* slot = active_slots[s_i];
        slot->age += 1;
        slot->steps_since_hit += 1;

        int32_t n_p = 0;
        for (int32_t k = slot_pt_head_[s_i]; k >= 0; k = dyn_pt_next_[k]) {
            alloc_pts[n_p++] = dyn_indices[k];
        }

        // Zero-Doppler crossing VRU fallback (strictly slow ego & ZONE_DRIVABLE_ROAD)
        const double ego_spd_now = std::hypot(
            static_cast<double>(ego.vx_right_mps), static_cast<double>(ego.vy_fwd_mps)
        );
        if (n_p == 0 && slot->is_promoted_crossing && ego_spd_now <= t.zd_max_ego_spd_mps) {
            const double px_s = slot->imm.x_fused.v[0];
            const double py_s = slot->imm.x_fused.v[1];
            const double r2_zd = t.zd_assoc_radius_m * t.zd_assoc_radius_m;
            if (std::fabs(px_s) <= t.zd_max_abs_x_m && py_s >= t.zd_min_y_m && py_s <= t.zd_max_y_m) {
                for (int32_t pi = 0; pi < n && n_p < RPC_MAX_POINTS; ++pi) {
                    if (annotations.motion_class[pi] != RPC_MOTION_DYNAMIC &&
                        annotations.multipath_flag[pi] == RPC_MULTIPATH_NONE &&
                        annotations.clutter_hint[pi] == RPC_CLUTTER_OBJECT &&
                        annotations.scene_zone[pi] == RPC_ZONE_DRIVABLE_ROAD) {
                        const double dx = static_cast<double>(xr[pi]) - px_s;
                        const double dy = static_cast<double>(yr[pi]) - py_s;
                        if (dx * dx + dy * dy <= r2_zd) {
                            alloc_pts[n_p++] = pi;
                        }
                    }
                }
            }
        }

        if (n_p > 0) {
            // Linear-SNR weighted polar group centroid
            double w_lin[RPC_MAX_POINTS];
            double w_sum = 0.0;
            for (int32_t i = 0; i < n_p; ++i) {
                const double s_cl = clamp_d(static_cast<double>(snr_db[alloc_pts[i]]), 0.0, 45.0);
                w_lin[i] = std::pow(10.0, s_cl / 10.0);
                w_sum += w_lin[i];
            }
            const double inv_w = 1.0 / std::max(w_sum, 1e-9);

            double r_c = 0.0, sin_sum = 0.0, cos_sum = 0.0, vr_c = 0.0, ex_sum = 0.0;
            double r_mean = 0.0, th_mean = 0.0, vr_mean = 0.0;
            for (int32_t i = 0; i < n_p; ++i) {
                const int32_t gi = alloc_pts[i];
                const double wi = w_lin[i] * inv_w;
                const double ri = static_cast<double>(annotations.range_m[gi]);
                const double thi = static_cast<double>(annotations.azimuth_rad[gi]);
                const double vri = static_cast<double>(vr[gi]);
                r_c += wi * ri;
                sin_sum += wi * std::sin(thi);
                cos_sum += wi * std::cos(thi);
                vr_c += wi * vri;
                ex_sum += static_cast<double>(annotations.excess_snr_db[gi]);
                r_mean += ri;
                th_mean += thi;
                vr_mean += vri;
            }
            const double th_c = std::atan2(sin_sum, cos_sum);
            const double inv_np = 1.0 / static_cast<double>(n_p);
            const double ex_snr_c = ex_sum * inv_np;
            r_mean *= inv_np;
            th_mean *= inv_np;
            vr_mean *= inv_np;

            double disp_r = 0.0, disp_th = 0.0, disp_vr = 0.0;
            if (n_p >= 2) {
                for (int32_t i = 0; i < n_p; ++i) {
                    const int32_t gi = alloc_pts[i];
                    const double dr = static_cast<double>(annotations.range_m[gi]) - r_mean;
                    const double dth = static_cast<double>(annotations.azimuth_rad[gi]) - th_mean;
                    const double dvr = static_cast<double>(vr[gi]) - vr_mean;
                    disp_r += dr * dr;
                    disp_th += dth * dth;
                    disp_vr += dvr * dvr;
                }
                disp_r *= inv_np;
                disp_th *= inv_np;
                disp_vr *= inv_np;
            }

            double var_r, var_th, var_vr;
            profile_.polar_measurement_variances(r_c, th_c, ex_snr_c, var_r, var_th, var_vr);
            const double inv_sqrt_n = 1.0 / std::sqrt(static_cast<double>(n_p));
            Mat3 R_eff{};
            R_eff.m[0][0] = var_r * inv_sqrt_n + t.disp_var_weight * disp_r;
            R_eff.m[1][1] = var_th * inv_sqrt_n + t.disp_var_weight * disp_th;
            R_eff.m[2][2] = var_vr * inv_sqrt_n + t.disp_var_weight * disp_vr;

            const double vx_before = slot->imm.x_fused.v[2];
            const Vec3 z_polar{{r_c, th_c, vr_c}};
            const double nis = imm_ekf_update_polar(slot->imm, z_polar, R_eff, v_sens_x, v_sens_y);

            // Clamp single-hit lateral velocity spikes to prevent phantom crossing tracks
            const double dvx = slot->imm.x_fused.v[2] - vx_before;
            const double max_dvx = (slot->hits <= im.early_hits_thresh || n_p == 1)
                                       ? im.max_dvx_early_or_1pt
                                       : im.max_dvx_mature;
            if (std::fabs(dvx) > max_dvx) {
                const double vx_cap = vx_before + std::copysign(max_dvx, dvx);
                for (int m = 0; m < 2; ++m) {
                    slot->imm.x_models[m].v[2] = vx_cap;
                    slot->imm.x_models[m].v[4] = clamp_d(slot->imm.x_models[m].v[4], -im.clamped_ax_lim, im.clamped_ax_lim);
                }
                imm_ekf_fuse(slot->imm);
            }

            slot->hits += 1;
            slot->misses = 0;
            slot->last_num_pts = n_p;
            slot->excess_snr_ema = t.snr_ema_alpha * ex_snr_c + (1.0 - t.snr_ema_alpha) * slot->excess_snr_ema;

            // Range-rate (dR/dt) vs. Doppler consistency & unwindowed 8-ant angle-FFT sidelobe guard
            if (slot->prev_meas_r > 0.0 && slot->steps_since_hit >= 1 && slot->steps_since_hit <= t.dop_cons_max_gap_steps) {
                const double dt_cons = static_cast<double>(slot->steps_since_hit) * dt;
                slot->cum_dr_meas += (r_c - slot->prev_meas_r);
                slot->cum_dr_dop += 0.5 * (slot->prev_meas_vr + vr_c) * dt_cons;
                slot->dop_cons_dur_s += dt_cons;
            }
            slot->prev_meas_r = r_c;
            slot->prev_meas_vr = vr_c;
            slot->steps_since_hit = 0;

            bool is_sidelobe_viol = false;
            bool sidelobe_suspect = false;
            double rate_err = 0.0;
            if (slot->dop_cons_dur_s >= t.dop_cons_min_dur_s && slot->hits >= t.dop_cons_min_hits) {
                const double v_geom = slot->cum_dr_meas / slot->dop_cons_dur_s;
                const double v_dop = slot->cum_dr_dop / slot->dop_cons_dur_s;
                rate_err = std::fabs(v_geom - v_dop);
                const double abs_az_deg = std::fabs(th_c * kRadToDeg);
                const double ego_spd_xy = std::hypot(v_sens_x, v_sens_y);

                if (slot->dop_cons_dur_s >= t.dop_kill_min_dur_s &&
                    slot->hits >= t.dop_kill_min_hits &&
                    std::fabs(v_dop) > t.dop_kill_min_abs_vdop_mps) {
                    if (rate_err > std::max(t.dop_kill_abs_err_mps, t.dop_kill_rel_err * std::fabs(v_dop))) {
                        is_sidelobe_viol = true;
                    }
                }
                if (!is_sidelobe_viol &&
                    abs_az_deg >= t.sidelobe_min_abs_az_deg &&
                    ego_spd_xy >= t.sidelobe_min_ego_spd_mps &&
                    v_dop < t.sidelobe_max_vdop_mps) {
                    const double sin_m = std::sin(th_c);
                    const double sgn_a = (th_c >= 0.0) ? 1.0 : -1.0;
                    bool sidelobe_wall_match = false;
                    for (int k = 0; k < 3; ++k) {
                        const double sin_w = sin_m + sgn_a * t.sidelobe_d_sins[k];
                        if (std::fabs(sin_w) <= 0.995) {
                            const double th_w = std::asin(sin_w);
                            const double vr_w = -(v_sens_x * std::sin(th_w) + v_sens_y * std::cos(th_w));
                            if (std::fabs(vr_c - vr_w) <= std::max(t.sidelobe_vr_tol_min_mps, t.sidelobe_vr_tol_rel * std::fabs(vr_w))) {
                                sidelobe_wall_match = true;
                                break;
                            }
                        }
                    }
                    if (sidelobe_wall_match &&
                        (rate_err >= t.sidelobe_rate_err_mps || std::fabs(v_geom) <= t.sidelobe_geom_ratio * std::fabs(v_dop))) {
                        sidelobe_suspect = true;
                        if (slot->hits >= t.sidelobe_kill_min_hits && slot->dop_cons_dur_s >= t.sidelobe_kill_min_dur_s) {
                            is_sidelobe_viol = true;
                        }
                    }
                }
            }
            if (is_sidelobe_viol) {
                slot->active = false;
                continue;
            }

            // Bayesian log-odds existence boost
            const double snr_bonus = clamp_d(t.exist_snr_gain * ex_snr_c, t.exist_snr_min, t.exist_snr_max);
            const double nis_bonus = (nis < t.exist_nis_thresh) ? t.exist_nis_good_bonus : t.exist_nis_poor_bonus;
            slot->log_odds_exist = std::min(t.exist_lo_max, slot->log_odds_exist + t.exist_hit_base + nis_bonus + snr_bonus);

            // Raw measured world displacement since birth (immune to BPM Doppler pull!)
            const double meas_x = r_c * std::sin(th_c);
            const double meas_y = r_c * std::cos(th_c);
            const double disp_w = std::hypot(meas_x - slot->birth_x_warped, meas_y - slot->birth_y_warped);
            if (disp_w > slot->max_world_disp_m) {
                slot->max_world_disp_m = disp_w;
            }

            // Motion-aligned extent update
            const double vx_w = slot->imm.x_fused.v[2];
            const double vy_w = slot->imm.x_fused.v[3];
            const double world_spd = std::hypot(vx_w, vy_w);
            if (world_spd > t.extent_ori_min_spd_mps) {
                slot->orientation_deg = std::atan2(vx_w, vy_w) * kRadToDeg;
            }
            if (n_p >= 2) {
                const double hdg = slot->orientation_deg * kDegToRad;
                const double ux_h = std::sin(hdg);
                const double uy_h = std::cos(hdg);
                const double fx = slot->imm.x_fused.v[0];
                const double fy = slot->imm.x_fused.v[1];
                double al_min = std::numeric_limits<double>::infinity(), al_max = -al_min;
                double ac_min = std::numeric_limits<double>::infinity(), ac_max = -ac_min;
                for (int32_t i = 0; i < n_p; ++i) {
                    const int32_t gi = alloc_pts[i];
                    const double dx = static_cast<double>(xr[gi]) - fx;
                    const double dy = static_cast<double>(yr[gi]) - fy;
                    const double al = dx * ux_h + dy * uy_h;
                    const double ac = dx * uy_h - dy * ux_h;
                    if (al < al_min) al_min = al;
                    if (al > al_max) al_max = al;
                    if (ac < ac_min) ac_min = ac;
                    if (ac > ac_max) ac_max = ac;
                }
                const double meas_maj = clamp_d((al_max - al_min) + 0.8, 1.0, 12.0);
                const double meas_min = clamp_d((ac_max - ac_min) + 0.6, 0.8, 4.0);
                slot->major_size = t.extent_ema_alpha * meas_maj + (1.0 - t.extent_ema_alpha) * slot->major_size;
                slot->minor_size = t.extent_ema_alpha * meas_min + (1.0 - t.extent_ema_alpha) * slot->minor_size;
            }

            // Lifecycle confirmation with physical displacement consistency guard
            const double p_exist = sigmoid(slot->log_odds_exist);
            if (slot->state == RPC_TRACK_STATE_TENTATIVE) {
                const double elapsed_s = std::max(static_cast<double>(slot->age) * dt, 0.15);
                const double disp_rate = slot->max_world_disp_m / elapsed_s;
                const bool dop_consistent =
                    (disp_rate >= t.conf_disp_rate_ratio * std::min(world_spd, 16.0)) ||
                    (slot->max_world_disp_m >= t.conf_disp_override_m);

                bool on_boundary = false;
                if (road_corridor != nullptr) {
                    const int b_ix = world_to_ix(meas_x);
                    const int b_iy = world_to_iy(meas_y);
                    if (grid_in_bounds(b_iy, b_ix)) {
                        on_boundary = (road_corridor->zone_grid[b_iy * RPC_GRID_NX + b_ix] == RPC_ZONE_ROAD_BOUNDARY);
                    }
                }
                const int32_t min_hits_conf = on_boundary
                                                  ? t.conf_min_hits_boundary
                                                  : ((sidelobe_suspect || rate_err > t.conf_rate_err_strict_mps)
                                                         ? t.conf_min_hits_suspect
                                                         : t.conf_min_hits_normal);
                double disp_req = on_boundary ? t.conf_disp_req_boundary_m : t.conf_disp_req_normal_m;
                const bool fast_dense_ok = (!sidelobe_suspect && !on_boundary &&
                                            rate_err <= t.conf_rate_err_strict_mps &&
                                            slot->hits >= t.conf_fast_dense_hits &&
                                            slot->last_num_pts > t.conf_fast_dense_min_pts);
                if (fast_dense_ok) {
                    disp_req = std::min(disp_req, t.conf_fast_dense_disp_m);
                }
                const bool hits_ok = (slot->hits >= min_hits_conf) ||
                                     fast_dense_ok ||
                                     (!sidelobe_suspect && !on_boundary &&
                                      rate_err <= t.conf_rate_err_strict_mps &&
                                      slot->hits >= t.conf_fast_hits &&
                                      slot->max_world_disp_m >= t.conf_fast_disp_m);
                const bool lat_ok = (std::fabs(vx_w) <= t.conf_lat_vx_normal_mps) ||
                                    (slot->hits >= t.conf_lat_vx_high_hits &&
                                     std::fabs(vx_w) <= t.conf_lat_vx_high_mps &&
                                     slot->dop_cons_dur_s >= t.conf_lat_vx_high_dur_s);
                if (hits_ok && lat_ok && p_exist >= t.conf_min_p_exist &&
                    slot->max_world_disp_m >= disp_req && dop_consistent) {
                    slot->state = RPC_TRACK_STATE_CONFIRMED;
                }
            } else if (slot->state == RPC_TRACK_STATE_COASTED) {
                slot->state = RPC_TRACK_STATE_CONFIRMED;
            }

            // Promoted-crossing self-correction guard
            bool has_real_dyn = false;
            for (int32_t i = 0; i < n_p; ++i) {
                if (annotations.motion_class[alloc_pts[i]] == RPC_MOTION_DYNAMIC) {
                    has_real_dyn = true;
                    break;
                }
            }
            slot->promoted_no_dyn_streak = has_real_dyn ? 0 : (slot->promoted_no_dyn_streak + 1);
            if (slot->is_promoted_crossing &&
                ((slot->promoted_no_dyn_streak >= t.promo_no_dyn_kill_streak && world_spd < t.promo_no_dyn_max_spd_mps) ||
                 (slot->age >= t.promo_stall_age && slot->max_world_disp_m < t.promo_stall_max_disp_m))) {
                slot->active = false;
                continue;
            }

            // Confirmed stationary-clutter pruner & clean D* -> S* handoff at traffic lights
            if (slot->state == RPC_TRACK_STATE_CONFIRMED) {
                if (world_spd < t.stat_prune_spd_mps) {
                    slot->stationary_streak += 1;
                } else {
                    slot->stationary_streak = std::max(0, slot->stationary_streak - 3);
                }
                const int32_t req_streak = slot->is_promoted_crossing ? t.stat_prune_streak_promo : t.stat_prune_streak_normal;
                if (slot->stationary_streak >= req_streak) {
                    const bool in_outer_clutter =
                        (std::fabs(slot->imm.x_fused.v[0]) >= t.stat_prune_outer_abs_x_m) &&
                        (slot->excess_snr_ema < t.stat_prune_outer_max_snr_db);
                    bool on_bnd = false;
                    if (road_corridor != nullptr) {
                        const int b_ix = world_to_ix(meas_x);
                        const int b_iy = world_to_iy(meas_y);
                        on_bnd = (road_corridor->zone_grid[b_iy * RPC_GRID_NX + b_ix] != RPC_ZONE_DRIVABLE_ROAD);
                    }
                    const bool full_stop_handoff =
                        (!slot->is_promoted_crossing) &&
                        (world_spd < t.handoff_stop_spd_mps) &&
                        (slot->stationary_streak >= t.handoff_stop_streak);
                    if (on_bnd || in_outer_clutter || full_stop_handoff) {
                        slot->active = false;
                        continue;
                    }
                }
            }

            for (int32_t i = 0; i < n_p; ++i) {
                annotations.assigned_track_id[alloc_pts[i]] = slot->tid;
                annotations.clutter_hint[alloc_pts[i]] = RPC_CLUTTER_OBJECT;
            }
        } else {
            // Missed frame -> coast & decay existence
            slot->misses += 1;
            slot->last_num_pts = 0;
            const double decay = (slot->state == RPC_TRACK_STATE_CONFIRMED || slot->state == RPC_TRACK_STATE_COASTED)
                                     ? t.exist_miss_decay_confirmed
                                     : t.exist_miss_decay_tentative;
            slot->log_odds_exist = std::max(t.exist_lo_min, slot->log_odds_exist - decay);
            const double p_exist = sigmoid(slot->log_odds_exist);

            if (slot->state == RPC_TRACK_STATE_TENTATIVE) {
                const int32_t tent_max_miss = (slot->imm.x_fused.v[1] >= t.tent_far_range_m)
                                                  ? t.tent_max_miss_far
                                                  : t.tent_max_miss_near;
                if (slot->misses > tent_max_miss ||
                    p_exist < t.tent_min_p_exist ||
                    (slot->age >= t.tent_stall_age && slot->max_world_disp_m < t.tent_stall_max_disp_m)) {
                    slot->active = false;
                }
            } else {
                slot->state = RPC_TRACK_STATE_COASTED;
                for (int m = 0; m < 2; ++m) {
                    slot->imm.x_models[m].v[2] *= t.coast_vx_decay;
                    slot->imm.x_models[m].v[4] *= t.coast_ax_decay;
                    slot->imm.x_models[m].v[5] *= t.coast_ay_decay;
                }
                imm_ekf_fuse(slot->imm);
                {
                    const double c_spd = std::hypot(slot->imm.x_fused.v[2], slot->imm.x_fused.v[3]);
                    if (c_spd < t.stat_prune_spd_mps) {
                        slot->stationary_streak += 1;
                        const int32_t req_streak = slot->is_promoted_crossing ? t.stat_prune_streak_promo : t.stat_prune_streak_normal;
                        if (slot->stationary_streak >= req_streak &&
                            std::fabs(slot->imm.x_fused.v[0]) >= t.stat_prune_outer_abs_x_m &&
                            slot->excess_snr_ema < t.stat_prune_outer_max_snr_db) {
                            slot->active = false;
                            continue;
                        }
                    } else {
                        slot->stationary_streak = std::max(0, slot->stationary_streak - 3);
                    }
                }
                const bool out_of_fov = (slot->imm.x_fused.v[1] < t.fov_min_y_m ||
                                         slot->imm.x_fused.v[1] > t.fov_max_y_m ||
                                         std::fabs(slot->imm.x_fused.v[0]) > t.fov_max_abs_x_m);
                const bool is_lat_cross = (slot->imm.x_fused.v[1] < t.coast_lat_cross_max_y_m &&
                                           std::fabs(slot->imm.x_fused.v[2]) > t.coast_lat_cross_min_vx_mps);
                const int32_t max_coast = is_lat_cross ? t.coast_max_miss_lat_cross : t.coast_max_miss_normal;
                if (slot->misses > max_coast || p_exist < t.coast_min_p_exist || out_of_fov) {
                    slot->active = false;
                }
            }
        }
    }

    // 4. Merge redundant overlapping dynamic tracks (keeps older/higher-existence ID)
    for (int i = 0; i < RPC_MAX_DYNAMIC_TRACKS; ++i) {
        DynamicSlot& si = slots_[i];
        if (!si.active) continue;
        for (int j = i + 1; j < RPC_MAX_DYNAMIC_TRACKS; ++j) {
            DynamicSlot& sj = slots_[j];
            if (!sj.active) continue;
            const double d_pos = std::hypot(si.imm.x_fused.v[0] - sj.imm.x_fused.v[0],
                                            si.imm.x_fused.v[1] - sj.imm.x_fused.v[1]);
            const double d_vel = std::hypot(si.imm.x_fused.v[2] - sj.imm.x_fused.v[2],
                                            si.imm.x_fused.v[3] - sj.imm.x_fused.v[3]);
            if (d_pos < t.merge_max_dpos_m && d_vel < t.merge_max_dvel_mps) {
                const int ci = (si.state == RPC_TRACK_STATE_CONFIRMED) ? 1 : 0;
                const int cj = (sj.state == RPC_TRACK_STATE_CONFIRMED) ? 1 : 0;
                const bool keep_i = (ci > cj) ||
                                    (ci == cj && si.hits > sj.hits) ||
                                    (ci == cj && si.hits == sj.hits && si.log_odds_exist >= sj.log_odds_exist);
                if (keep_i) {
                    sj.active = false;
                } else {
                    si.active = false;
                    break;
                }
            }
        }
    }

    // 5. Unallocated dynamic points -> 2D Polar DBSCAN -> Tentative Track Birth
    int32_t uncl_global[RPC_MAX_POINTS];
    float uncl_r[RPC_MAX_POINTS], uncl_th[RPC_MAX_POINTS], uncl_wvr[RPC_MAX_POINTS], uncl_snr[RPC_MAX_POINTS];
    int32_t n_uncl = 0;
    for (int32_t k = 0; k < n_dyn; ++k) {
        if (pt_claimed[k] != 0) continue;
        const int32_t gi = dyn_indices[k];
        uncl_global[n_uncl] = gi;
        uncl_r[n_uncl] = annotations.range_m[gi];
        uncl_th[n_uncl] = annotations.azimuth_rad[gi];
        uncl_wvr[n_uncl] = annotations.world_vr_mps[gi];
        uncl_snr[n_uncl] = annotations.excess_snr_db[gi];
        ++n_uncl;
    }

    if (n_uncl > 0) {
        run_polar_dbscan_2d(n_uncl, uncl_r, uncl_th, uncl_wvr, uncl_snr, dbscan_out_);
        for (int32_t c = 0; c < dbscan_out_.num_clusters; ++c) {
            const int32_t sz = dbscan_out_.cluster_size[c];
            const int32_t* loc_pts = dbscan_out_.member_indices + dbscan_out_.cluster_offset[c];

            double sx = 0.0, sy = 0.0, s_ex = 0.0, s_wvr = 0.0, s_vr = 0.0;
            double x_min = std::numeric_limits<double>::infinity(), x_max = -x_min;
            double y_min = std::numeric_limits<double>::infinity(), y_max = -y_min;
            for (int32_t m = 0; m < sz; ++m) {
                const int32_t gi = uncl_global[loc_pts[m]];
                const double px = static_cast<double>(xr[gi]);
                const double py = static_cast<double>(yr[gi]);
                sx += px;
                sy += py;
                s_ex += static_cast<double>(annotations.excess_snr_db[gi]);
                s_wvr += static_cast<double>(annotations.world_vr_mps[gi]);
                s_vr += static_cast<double>(vr[gi]);
                if (px < x_min) x_min = px;
                if (px > x_max) x_max = px;
                if (py < y_min) y_min = py;
                if (py > y_max) y_max = py;
            }
            const double inv_sz = 1.0 / static_cast<double>(sz);
            const double cx = sx * inv_sz;
            const double cy = sy * inv_sz;
            if (cy < t.birth_min_y_m || cy > t.birth_max_y_m || std::fabs(cx) > t.birth_max_abs_x_m) continue;

            const double ex_snr_m = s_ex * inv_sz;
            if (std::fabs(cx) > t.birth_outer_abs_x_m && (sz < 2 || ex_snr_m < 0.0)) continue;

            const int32_t ov_birth = classify_static_overlap(
                cx, cy, road_corridor, static_tracks, num_static_tracks,
                occ_log_odds, occ_hits, occ_cell_class
            );
            const double mean_wvr = s_wvr * inv_sz;
            if (!allow_dynamic_birth_on_static(ov_birth, sz, mean_wvr, ex_snr_m)) continue;

            bool too_close = false;
            for (int i = 0; i < RPC_MAX_DYNAMIC_TRACKS; ++i) {
                if (slots_[i].active &&
                    std::hypot(cx - slots_[i].imm.x_fused.v[0], cy - slots_[i].imm.x_fused.v[1]) < t.birth_prox_supp_m) {
                    too_close = true;
                    break;
                }
            }
            if (too_close) continue;

            const double az_c = std::atan2(cx, std::max(cy, 1e-3));
            const double vy_w0 = clamp_d(mean_wvr / std::max(std::cos(az_c), 0.55), -30.0, 35.0);
            const double span_x = (sz > 1) ? ((x_max - x_min) + 0.8) : 1.2;
            const double span_y = (sz > 1) ? ((y_max - y_min) + 0.8) : 1.4;

            DynamicSlot* new_slot = spawn_track(
                cx, cy, 0.0, vy_w0,
                std::max(span_x, span_y), std::min(span_x, span_y),
                ex_snr_m, sz, false, s_vr * inv_sz
            );
            if (new_slot != nullptr) {
                for (int32_t m = 0; m < sz; ++m) {
                    const int32_t gi = uncl_global[loc_pts[m]];
                    annotations.assigned_track_id[gi] = new_slot->tid;
                    annotations.clutter_hint[gi] = RPC_CLUTTER_OBJECT;
                }
            }
        }
    }

    // 6. Static-to-Dynamic cross-cell VRU promotions
    for (int32_t p_i = 0; p_i < num_promotions; ++p_i) {
        const StaticPromotion& pr = promotions[p_i];
        bool too_close = false;
        for (int i = 0; i < RPC_MAX_DYNAMIC_TRACKS; ++i) {
            if (slots_[i].active &&
                std::hypot(pr.x - slots_[i].imm.x_fused.v[0], pr.y - slots_[i].imm.x_fused.v[1]) < t.promo_prox_supp_m) {
                too_close = true;
                break;
            }
        }
        if (!too_close) {
            spawn_track(pr.x, pr.y, pr.vx_est, pr.vy_est, 1.2, 0.9, 0.0, 0, true, 0.0);
        }
    }

    // 6B. DOGMa / SceneAnalyzer Static Dominance Pruner
    for (int i = 0; i < RPC_MAX_DYNAMIC_TRACKS; ++i) {
        DynamicSlot& s = slots_[i];
        if (!s.active) continue;
        const double sx_d = s.imm.x_fused.v[0];
        const double sy_d = s.imm.x_fused.v[1];
        const double w_spd = std::hypot(s.imm.x_fused.v[2], s.imm.x_fused.v[3]);
        const int32_t ov = classify_static_overlap(
            sx_d, sy_d, road_corridor, static_tracks, num_static_tracks,
            occ_log_odds, occ_hits, occ_cell_class
        );
        if (should_prune_by_static_dominance(
                ov, w_spd, s.hits, s.age, s.max_world_disp_m, s.is_promoted_crossing)) {
            s.active = false;
        }
    }

    // 7. Emit TrackOutput snapshots (world velocity -> sensor-relative velocity)
    for (int i = 0; i < RPC_MAX_DYNAMIC_TRACKS; ++i) {
        const DynamicSlot& s = slots_[i];
        if (!s.active) continue;

        if (s.state == RPC_TRACK_STATE_COASTED) {
            const bool is_lat = (s.imm.x_fused.v[1] < t.coast_lat_cross_max_y_m &&
                                 std::fabs(s.imm.x_fused.v[2]) > t.coast_lat_cross_min_vx_mps);
            const bool is_young = (s.hits < t.coast_young_hits_thresh);
            const int32_t max_emit_miss = is_lat ? t.coast_emit_miss_lat_cross
                                                 : (is_young ? t.coast_emit_miss_young : t.coast_emit_miss_mature);
            if (s.misses > max_emit_miss) continue;
        }

        if (out_num_dynamic_tracks >= RPC_MAX_DYNAMIC_TRACKS) break;
        const double p_exist = sigmoid(s.log_odds_exist);

        RpcTrackOutput tr{};
        tr.tid = s.tid;
        tr.x = static_cast<float>(s.imm.x_fused.v[0]);
        tr.y = static_cast<float>(s.imm.x_fused.v[1]);
        tr.vx = static_cast<float>(s.imm.x_fused.v[2] - static_cast<double>(ego.vx_right_mps));
        tr.vy = static_cast<float>(s.imm.x_fused.v[3] - static_cast<double>(ego.vy_fwd_mps));
        tr.ax = static_cast<float>(s.imm.x_fused.v[4]);
        tr.ay = static_cast<float>(s.imm.x_fused.v[5]);
        tr.major_size = static_cast<float>(s.major_size);
        tr.minor_size = static_cast<float>(s.minor_size);
        tr.orientation_deg = static_cast<float>(s.orientation_deg);
        tr.state = s.state;
        tr.is_stationary = 0;
        tr.existence_prob = static_cast<float>(p_exist);
        tr.confidence_pct = static_cast<int32_t>(std::lround(p_exist * 100.0));
        tr.num_points = s.last_num_pts;
        tr.excess_snr_mean = static_cast<float>(s.excess_snr_ema);
        tr.class_hint = (s.major_size >= t.vehicle_min_major_m || s.excess_snr_ema >= t.vehicle_min_excess_snr_db)
                            ? RPC_CLASS_VEHICLE
                            : RPC_CLASS_VRU;
        tr.age_frames = s.age;
        tr.hits = s.hits;
        tr.misses = s.misses;
        out_dynamic_tracks[out_num_dynamic_tracks++] = tr;
    }
}

}  // namespace rpc
