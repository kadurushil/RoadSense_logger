#include "gtrack_manager.hpp"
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

void GtrackDynamicTracker::reset() {
    for (int i = 0; i < RPC_MAX_DYNAMIC_TRACKS; ++i) {
        slots_[i].active = false;
    }
    next_tid_ = RPC_DYNAMIC_TID_START;
}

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

int32_t GtrackDynamicTracker::classify_static_overlap(
    double px,
    double py,
    const RoadCorridorBuf* road_corridor,
    const RpcTrackOutput* static_tracks,
    int32_t num_static_tracks,
    const float* occ_log_odds,
    const float* occ_hits,
    const uint8_t* occ_cell_class
) {
    int32_t level = 0;
    if (road_corridor != nullptr) {
        const int b_ix = world_to_ix(px);
        const int b_iy = world_to_iy(py);
        if (grid_in_bounds(b_iy, b_ix)) {
            const int cidx = b_iy * RPC_GRID_NX + b_ix;
            const uint8_t z = road_corridor->zone_grid[cidx];
            if (z == RPC_ZONE_BEYOND_STRUCTURE) {
                return 2;
            }
            if (z == RPC_ZONE_ROAD_BOUNDARY) {
                level = std::max(level, 1);
            }
            if (occ_cell_class != nullptr) {
                const uint8_t cc = occ_cell_class[cidx];
                if (cc == RPC_CLUTTER_GUARDRAIL || cc == RPC_CLUTTER_BUILDING ||
                    cc == RPC_CLUTTER_FOLIAGE || cc == RPC_CLUTTER_OVERHEAD_SIGN) {
                    return 2;
                }
            }
            if (occ_log_odds != nullptr && occ_hits != nullptr) {
                if (occ_log_odds[cidx] >= 3.0f && occ_hits[cidx] >= 3.5f) {
                    level = std::max(level, 1);
                }
            }
        }

        for (int32_t i = 0; i < road_corridor->num_structures; ++i) {
            const RpcSceneStructure& s = road_corridor->structures[i];
            const double dx = px - static_cast<double>(s.cx_m);
            const double dy = py - static_cast<double>(s.cy_m);
            if (s.label == RPC_STRUCT_POLE_EXEMPT) {
                if ((dx * dx + dy * dy) <= (1.25 * 1.25)) {
                    return 2;
                }
            } else if (s.label == RPC_STRUCT_WALL ||
                       s.label == RPC_STRUCT_BUILDING ||
                       s.label == RPC_STRUCT_FOLIAGE_CURB) {
                const double ca = std::cos(static_cast<double>(s.angle_rad));
                const double sa = std::sin(static_cast<double>(s.angle_rad));
                const double u = std::fabs(dx * ca + dy * sa);
                const double v = std::fabs(-dx * sa + dy * ca);
                if (u <= (0.5 * static_cast<double>(s.l_maj_m) + 0.55) &&
                    v <= (0.5 * static_cast<double>(s.l_min_m) + 0.55)) {
                    return 2;
                }
            } else if (s.label == RPC_STRUCT_HARD_GUARD || s.label == RPC_STRUCT_ROAD_OBJECT) {
                const double ca = std::cos(static_cast<double>(s.angle_rad));
                const double sa = std::sin(static_cast<double>(s.angle_rad));
                const double u = std::fabs(dx * ca + dy * sa);
                const double v = std::fabs(-dx * sa + dy * ca);
                if (u <= (0.5 * static_cast<double>(s.l_maj_m) + 0.45) &&
                    v <= (0.5 * static_cast<double>(s.l_min_m) + 0.45)) {
                    level = std::max(level, 1);
                }
            }
        }
    }

    if (static_tracks != nullptr && num_static_tracks > 0) {
        for (int32_t i = 0; i < num_static_tracks; ++i) {
            const RpcTrackOutput& st = static_tracks[i];
            if (st.hits < 4) continue;
            const double r_s = std::max(0.5 * static_cast<double>(st.major_size), 1.2) + 0.45;
            if (std::hypot(px - static_cast<double>(st.x), py - static_cast<double>(st.y)) <= r_s) {
                level = std::max(level, 1);
                break;
            }
        }
    }
    return level;
}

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
    out_num_dynamic_tracks = 0;
    const double dt = clamp_d(static_cast<double>(dt_s), 0.005, 0.25);
    const int32_t n = (num_points > RPC_MAX_POINTS) ? RPC_MAX_POINTS : ((num_points < 0) ? 0 : num_points);

    // 1. Predict all active tracks with exact ego compensation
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

    // 2. Collect eligible dynamic non-multipath, non-noise points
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
            if (pr < 0.5 || pr > 110.0) continue;

            double var_r, var_th, var_vr;
            profile_.polar_measurement_variances(pr, pth, slot->excess_snr_ema, var_r, var_th, var_vr);
            const double ext_r = 0.5 * slot->major_size;
            const double ext_th = std::atan2(0.5 * std::max(slot->minor_size, 1.2), std::max(pr, 2.0));
            Mat3 R_gate{};
            R_gate.m[0][0] = var_r + ext_r * ext_r;
            R_gate.m[1][1] = var_th + ext_th * ext_th;
            R_gate.m[2][2] = var_vr + 0.35;

            Mat3 S = mat3_innovation_cov(H, slot->imm.P_fused, R_gate, 1e-5);
            Mat3 S_inv{};
            double det_S = 0.0;
            if (!mat3_inv(S, S_inv, det_S)) continue;

            const double chi2_lim = is_conf ? 16.0 : 10.5;
            const double max_dr = is_conf ? 3.8 : 2.6;
            const double max_dth = std::max(5.0 * kDegToRad, std::atan2(is_conf ? 2.2 : 1.5, std::max(pr, 2.0)));
            const double max_dvr = is_conf ? 2.8 : 2.0;
            const double priority_bias = is_conf ? 0.0 : 2.5;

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

        // Link claimed points into per-slot singly-linked lists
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

        // Zero-Doppler Crossing VRU Association Fallback (Scenario 7: S14373 @ 2.1 m/s)
        // Only runs at slow/creep ego speeds (<= 4.0 m/s) and strictly inside RPC_ZONE_DRIVABLE_ROAD!
        const double ego_spd_now = std::hypot(
            static_cast<double>(ego.vx_right_mps), static_cast<double>(ego.vy_fwd_mps)
        );
        if (n_p == 0 && slot->is_promoted_crossing && ego_spd_now <= 4.0) {
            const double px_s = slot->imm.x_fused.v[0];
            const double py_s = slot->imm.x_fused.v[1];
            if (std::fabs(px_s) <= 8.0 && py_s >= 0.8 && py_s <= 35.0) {
                for (int32_t pi = 0; pi < n && n_p < RPC_MAX_POINTS; ++pi) {
                    if (annotations.motion_class[pi] != RPC_MOTION_DYNAMIC &&
                        annotations.multipath_flag[pi] == RPC_MULTIPATH_NONE &&
                        annotations.clutter_hint[pi] == RPC_CLUTTER_OBJECT &&
                        annotations.scene_zone[pi] == RPC_ZONE_DRIVABLE_ROAD) {
                        const double dx = static_cast<double>(xr[pi]) - px_s;
                        const double dy = static_cast<double>(yr[pi]) - py_s;
                        if (dx * dx + dy * dy <= 1.25 * 1.25) {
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
            R_eff.m[0][0] = var_r * inv_sqrt_n + 0.35 * disp_r;
            R_eff.m[1][1] = var_th * inv_sqrt_n + 0.35 * disp_th;
            R_eff.m[2][2] = var_vr * inv_sqrt_n + 0.35 * disp_vr;

            const double vx_before = slot->imm.x_fused.v[2];
            const Vec3 z_polar{{r_c, th_c, vr_c}};
            const double nis = imm_ekf_update_polar(slot->imm, z_polar, R_eff, v_sens_x, v_sens_y);

            // Clamp single-hit lateral velocity spikes
            const double dvx = slot->imm.x_fused.v[2] - vx_before;
            const double max_dvx = (slot->hits <= 5 || n_p == 1) ? 1.35 : 2.6;
            if (std::fabs(dvx) > max_dvx) {
                const double vx_cap = vx_before + std::copysign(max_dvx, dvx);
                for (int m = 0; m < 2; ++m) {
                    slot->imm.x_models[m].v[2] = vx_cap;
                    slot->imm.x_models[m].v[4] = clamp_d(slot->imm.x_models[m].v[4], -2.5, 2.5);
                }
                imm_ekf_fuse(slot->imm);
            }

            slot->hits += 1;
            slot->misses = 0;
            slot->last_num_pts = n_p;
            slot->excess_snr_ema = 0.3 * ex_snr_c + 0.7 * slot->excess_snr_ema;

            // Range-rate vs Doppler consistency & angle-FFT sidelobe wall rejection
            if (slot->prev_meas_r > 0.0 && slot->steps_since_hit >= 1 && slot->steps_since_hit <= 3) {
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
            if (slot->dop_cons_dur_s >= 0.09 && slot->hits >= 3) {
                const double v_geom = slot->cum_dr_meas / slot->dop_cons_dur_s;
                const double v_dop = slot->cum_dr_dop / slot->dop_cons_dur_s;
                rate_err = std::fabs(v_geom - v_dop);
                const double abs_az_deg = std::fabs(th_c * kRadToDeg);
                const double ego_spd_xy = std::hypot(v_sens_x, v_sens_y);

                if (slot->dop_cons_dur_s >= 0.45 && slot->hits >= 6 && std::fabs(v_dop) > 1.5) {
                    if (rate_err > std::max(2.8, 0.55 * std::fabs(v_dop))) {
                        is_sidelobe_viol = true;
                    }
                }
                if (!is_sidelobe_viol && abs_az_deg >= 20.0 && ego_spd_xy >= 2.5 && v_dop < -0.5) {
                    const double sin_m = std::sin(th_c);
                    const double sgn_a = (th_c >= 0.0) ? 1.0 : -1.0;
                    constexpr double d_sins[3] = {0.375, 0.625, 0.28};
                    bool sidelobe_wall_match = false;
                    for (int k = 0; k < 3; ++k) {
                        const double sin_w = sin_m + sgn_a * d_sins[k];
                        if (std::fabs(sin_w) <= 0.995) {
                            const double th_w = std::asin(sin_w);
                            const double vr_w = -(v_sens_x * std::sin(th_w) + v_sens_y * std::cos(th_w));
                            if (std::fabs(vr_c - vr_w) <= std::max(1.1, 0.35 * std::fabs(vr_w))) {
                                sidelobe_wall_match = true;
                                break;
                            }
                        }
                    }
                    if (sidelobe_wall_match && (rate_err >= 1.10 || std::fabs(v_geom) <= 0.55 * std::fabs(v_dop))) {
                        sidelobe_suspect = true;
                        if (slot->hits >= 5 && slot->dop_cons_dur_s >= 0.25) {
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
            const double snr_bonus = clamp_d(0.12 * ex_snr_c, -0.35, 0.55);
            const double nis_bonus = (nis < 9.0) ? 0.55 : 0.25;
            slot->log_odds_exist = std::min(6.0, slot->log_odds_exist + 0.85 + nis_bonus + snr_bonus);

            // Raw measured world displacement since birth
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
            if (world_spd > 0.8) {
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
                slot->major_size = 0.20 * meas_maj + 0.80 * slot->major_size;
                slot->minor_size = 0.20 * meas_min + 0.80 * slot->minor_size;
            }

            // Lifecycle confirmation
            const double p_exist = sigmoid(slot->log_odds_exist);
            if (slot->state == RPC_TRACK_STATE_TENTATIVE) {
                const double elapsed_s = std::max(static_cast<double>(slot->age) * dt, 0.15);
                const double disp_rate = slot->max_world_disp_m / elapsed_s;
                const bool dop_consistent =
                    (disp_rate >= 0.24 * std::min(world_spd, 16.0)) || (slot->max_world_disp_m >= 1.8);

                bool on_boundary = false;
                if (road_corridor != nullptr) {
                    const int b_ix = world_to_ix(meas_x);
                    const int b_iy = world_to_iy(meas_y);
                    if (grid_in_bounds(b_iy, b_ix)) {
                        on_boundary = (road_corridor->zone_grid[b_iy * RPC_GRID_NX + b_ix] == RPC_ZONE_ROAD_BOUNDARY);
                    }
                }
                const int32_t min_hits_conf = on_boundary ? 8 : ((sidelobe_suspect || rate_err > 1.35) ? 6 : 4);
                const double disp_req = on_boundary ? 1.80 : 0.60;
                const bool hits_ok = (slot->hits >= min_hits_conf) ||
                                     (!sidelobe_suspect && !on_boundary && rate_err <= 1.35 &&
                                      slot->hits >= 3 && slot->max_world_disp_m >= 1.0);
                const bool lat_ok = (std::fabs(vx_w) <= 2.2) ||
                                    (slot->hits >= 5 && std::fabs(vx_w) <= 6.5 && slot->dop_cons_dur_s >= 0.25);
                if (hits_ok && lat_ok && p_exist >= 0.74 && slot->max_world_disp_m >= disp_req && dop_consistent) {
                    slot->state = RPC_TRACK_STATE_CONFIRMED;
                }
            } else if (slot->state == RPC_TRACK_STATE_COASTED) {
                slot->state = RPC_TRACK_STATE_CONFIRMED;
            }

            // Promoted-Crossing Self-Correction Guard: if a promoted track receives no MOTION_DYNAMIC
            // points and sits with low world speed (< 0.55 m/s) or no displacement, kill it rapidly!
            bool has_real_dyn = false;
            for (int32_t i = 0; i < n_p; ++i) {
                if (annotations.motion_class[alloc_pts[i]] == RPC_MOTION_DYNAMIC) {
                    has_real_dyn = true;
                    break;
                }
            }
            if (!has_real_dyn) {
                slot->promoted_no_dyn_streak += 1;
            } else {
                slot->promoted_no_dyn_streak = 0;
            }
            if (slot->is_promoted_crossing &&
                ((slot->promoted_no_dyn_streak >= 8 && world_spd < 0.55) ||
                 (slot->age >= 10 && slot->max_world_disp_m < 0.85))) {
                slot->active = false;
                continue;
            }

            // Confirmed Stationary-Clutter Pruner (D75): kill roadside trees/foliage that got confirmed
            // or falsely promoted during acceleration and then sit motionless (world_spd < 0.65 m/s).
            if (slot->state == RPC_TRACK_STATE_CONFIRMED) {
                if (world_spd < 0.65) {
                    slot->stationary_streak += 1;
                } else {
                    slot->stationary_streak = std::max(0, slot->stationary_streak - 3);
                }
                const int32_t req_streak = slot->is_promoted_crossing ? 45 : 35;
                if (slot->stationary_streak >= req_streak) {
                    const bool in_outer_clutter =
                        (std::fabs(slot->imm.x_fused.v[0]) >= 1.8) && (slot->excess_snr_ema < 4.0);
                    bool on_bnd = false;
                    if (road_corridor != nullptr) {
                        const int b_ix = world_to_ix(meas_x);
                        const int b_iy = world_to_iy(meas_y);
                        on_bnd = (road_corridor->zone_grid[b_iy * RPC_GRID_NX + b_ix] != RPC_ZONE_DRIVABLE_ROAD);
                    }
                    // Clean D* -> S* handoff: any truly stopped vehicle (world_spd < 0.35 for >=45 frames)
                    // hands off cleanly to DOGMa static tracking so D* and S* never stack at traffic lights.
                    const bool full_stop_handoff =
                        (!slot->is_promoted_crossing) && (world_spd < 0.35) && (slot->stationary_streak >= 45);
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
                                     ? 0.36
                                     : 0.95;
            slot->log_odds_exist = std::max(-5.0, slot->log_odds_exist - decay);
            const double p_exist = sigmoid(slot->log_odds_exist);

            if (slot->state == RPC_TRACK_STATE_TENTATIVE) {
                const int32_t tent_max_miss = (slot->imm.x_fused.v[1] >= 22.0) ? 3 : 2;
                if (slot->misses > tent_max_miss || p_exist < 0.18 ||
                    (slot->age >= 10 && slot->max_world_disp_m < 0.45)) {
                    slot->active = false;
                }
            } else {
                slot->state = RPC_TRACK_STATE_COASTED;
                for (int m = 0; m < 2; ++m) {
                    slot->imm.x_models[m].v[2] *= 0.80;
                    slot->imm.x_models[m].v[4] *= 0.50;
                    slot->imm.x_models[m].v[5] *= 0.70;
                }
                imm_ekf_fuse(slot->imm);
                {
                    const double c_spd = std::hypot(slot->imm.x_fused.v[2], slot->imm.x_fused.v[3]);
                    if (c_spd < 0.65) {
                        slot->stationary_streak += 1;
                        const int32_t req_streak = slot->is_promoted_crossing ? 45 : 35;
                        if (slot->stationary_streak >= req_streak &&
                            std::fabs(slot->imm.x_fused.v[0]) >= 1.8 &&
                            slot->excess_snr_ema < 4.0) {
                            slot->active = false;
                            continue;
                        }
                    } else {
                        slot->stationary_streak = std::max(0, slot->stationary_streak - 3);
                    }
                }
                const bool out_of_fov = (slot->imm.x_fused.v[1] < 0.5 ||
                                         slot->imm.x_fused.v[1] > 105.0 ||
                                         std::fabs(slot->imm.x_fused.v[0]) > 55.0);
                const int32_t max_coast =
                    (slot->imm.x_fused.v[1] < 24.0 && std::fabs(slot->imm.x_fused.v[2]) > 1.8) ? 5 : 12;
                if (slot->misses > max_coast || p_exist < 0.14 || out_of_fov) {
                    slot->active = false;
                }
            }
        }
    }

    // 4. Merge redundant overlapping dynamic tracks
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
            if (d_pos < 2.2 && d_vel < 2.2) {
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
            if (cy < 1.5 || cy > 95.0 || std::fabs(cx) > 16.0) continue;

            const double ex_snr_m = s_ex * inv_sz;
            if (std::fabs(cx) > 9.0 && (sz < 2 || ex_snr_m < 0.0)) continue;

            // Trust DOGMa & SceneAnalyzer in Static vs. Dynamic Ambiguity!
            const int32_t ov_birth = classify_static_overlap(
                cx, cy, road_corridor, static_tracks, num_static_tracks,
                occ_log_odds, occ_hits, occ_cell_class
            );
            const double mean_wvr = s_wvr * inv_sz;
            if (ov_birth == 2 && !(sz >= 2 && std::fabs(mean_wvr) >= 3.2 && ex_snr_m >= 1.5)) {
                continue;
            }
            if (ov_birth == 1 && !(sz >= 2 && std::fabs(mean_wvr) >= 2.4)) {
                continue;
            }

            bool too_close = false;
            for (int i = 0; i < RPC_MAX_DYNAMIC_TRACKS; ++i) {
                if (slots_[i].active &&
                    std::hypot(cx - slots_[i].imm.x_fused.v[0], cy - slots_[i].imm.x_fused.v[1]) < 2.2) {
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

    // 6. Static-to-Dynamic Cross-Cell Promotions
    for (int32_t p_i = 0; p_i < num_promotions; ++p_i) {
        const StaticPromotion& pr = promotions[p_i];
        bool too_close = false;
        for (int i = 0; i < RPC_MAX_DYNAMIC_TRACKS; ++i) {
            if (slots_[i].active &&
                std::hypot(pr.x - slots_[i].imm.x_fused.v[0], pr.y - slots_[i].imm.x_fused.v[1]) < 2.0) {
                too_close = true;
                break;
            }
        }
        if (!too_close) {
            spawn_track(pr.x, pr.y, pr.vx_est, pr.vy_est, 1.2, 0.9, 0.0, 0, true, 0.0);
        }
    }

    // 6B. DOGMa / SceneAnalyzer Static Dominance Pruner:
    // Even if D* started BEFORE S* / SceneAnalyzer matured, once DOGMa confirms a static
    // WALL/BUILDING/FOLIAGE/POLE or S*/HARD_GUARD at that footprint, prune any ambiguous D* track!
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
        if (ov == 2) {
            if (w_spd < 2.2 || (s.hits <= 6 && w_spd < 5.5) || s.is_promoted_crossing ||
                (s.age >= 6 && s.max_world_disp_m < 1.5)) {
                s.active = false;
            }
        } else if (ov == 1) {
            if (s.is_promoted_crossing) {
                if (w_spd < 0.50 && s.hits >= 6) {
                    s.active = false;
                }
            } else if (w_spd < 1.65 || (s.hits <= 4 && w_spd < 2.2) ||
                       (s.age >= 6 && s.max_world_disp_m < 1.25)) {
                s.active = false;
            }
        }
    }

    // 7. Emit TrackOutput snapshots (world velocity -> sensor-relative velocity)
    for (int i = 0; i < RPC_MAX_DYNAMIC_TRACKS; ++i) {
        const DynamicSlot& s = slots_[i];
        if (!s.active) continue;

        if (s.state == RPC_TRACK_STATE_COASTED) {
            const bool is_lat = (s.imm.x_fused.v[1] < 24.0 && std::fabs(s.imm.x_fused.v[2]) > 1.8);
            const bool is_young = (s.hits < 7);
            const int32_t max_emit_miss = is_lat ? 1 : (is_young ? 2 : 8);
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
        tr.class_hint = (s.major_size >= 2.2 || s.excess_snr_ema >= 1.5) ? RPC_CLASS_VEHICLE : RPC_CLASS_VRU;
        tr.age_frames = s.age;
        tr.hits = s.hits;
        tr.misses = s.misses;
        out_dynamic_tracks[out_num_dynamic_tracks++] = tr;
    }
}

}  // namespace rpc
