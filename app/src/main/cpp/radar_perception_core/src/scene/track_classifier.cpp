/**
 * ========================================================================================
 * Stage B: Zero-Heap Vision-Supervised Track Classifier Impl (`track_classifier.cpp`)
 * ========================================================================================
 *
 * Exact C++17 mirror of `tools/radar_perception_core/scene/track_classifier.py` +
 * `tools/radar_classifier/feature_extractor.py`, executing the 30-feature Shallow Depth-4
 * GBDT in < 20 us/frame with zero per-frame heap allocation.
 * ========================================================================================
 */

#include "track_classifier.hpp"
#include "track_classifier_weights.hpp"
#include "../grid/grid_constants.hpp"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

namespace rpc {

namespace {

inline double sigmoid_d(double x) {
    if (x > 30.0) x = 30.0;
    if (x < -30.0) x = -30.0;
    return 1.0 / (1.0 + std::exp(-x));
}

inline double expected_car_points(double r_m) {
    if (r_m <= 15.0) return 5.0;
    if (r_m <= 30.0) return 5.0 - 2.0 * ((r_m - 15.0) / 15.0);
    if (r_m <= 50.0) return 3.0 - 1.0 * ((r_m - 30.0) / 20.0);
    return 2.0;
}

inline double ring_mean(const float* ring, int32_t len) {
    if (len <= 0) return 0.0;
    double s = 0.0;
    for (int32_t i = 0; i < len; ++i) s += static_cast<double>(ring[i]);
    return s / static_cast<double>(len);
}

inline double ring_std(const float* ring, int32_t len) {
    if (len < 2) return 0.0;
    const double m = ring_mean(ring, len);
    double v = 0.0;
    for (int32_t i = 0; i < len; ++i) {
        const double d = static_cast<double>(ring[i]) - m;
        v += d * d;
    }
    return std::sqrt(v / static_cast<double>(len));
}

inline double small_median(float* buf, int32_t n) {
    if (n <= 0) return 0.0;
    std::sort(buf, buf + n);
    if ((n & 1) == 1) return static_cast<double>(buf[n / 2]);
    return 0.5 * (static_cast<double>(buf[n / 2 - 1]) + static_cast<double>(buf[n / 2]));
}

}  // namespace

StageBTrackClassifier::StageBTrackClassifier() {
    reset();
}

void StageBTrackClassifier::reset() {
    for (int32_t i = 0; i < kMaxSlots; ++i) {
        slots_[i] = TrackSlot{};
    }
    std::memset(bg_ring_, 0, sizeof(bg_ring_));
    bg_head_ = 0;
    bg_len_ = 0;
    bg_snr_ref_ = 0.0;
}

void StageBTrackClassifier::warp_slots(const RpcEgoState& ego) {
    if (ego.is_standstill != 0) return;
    const double c = std::cos(static_cast<double>(ego.delta_yaw_rad));
    const double s = std::sin(static_cast<double>(ego.delta_yaw_rad));
    const double dx = static_cast<double>(ego.delta_x_m);
    const double dy = static_cast<double>(ego.delta_y_m);
    for (int32_t i = 0; i < kMaxSlots; ++i) {
        if (!slots_[i].active) continue;
        const double bx = slots_[i].birth_x_w - dx;
        const double by = slots_[i].birth_y_w - dy;
        slots_[i].birth_x_w = bx * c + by * s;
        slots_[i].birth_y_w = -bx * s + by * c;

        const double px = slots_[i].prev_x - dx;
        const double py = slots_[i].prev_y - dy;
        slots_[i].prev_x = px * c + py * s;
        slots_[i].prev_y = -px * s + py * c;
    }
}

StageBTrackClassifier::TrackSlot* StageBTrackClassifier::find_or_alloc_slot(int32_t tid, int32_t frame_idx) {
    int32_t free_idx = -1;
    int32_t oldest_idx = 0;
    int32_t oldest_frame = 0x7FFFFFFF;
    for (int32_t i = 0; i < kMaxSlots; ++i) {
        if (slots_[i].active && slots_[i].tid == tid) {
            return &slots_[i];
        }
        if (!slots_[i].active && free_idx < 0) {
            free_idx = i;
        }
        if (slots_[i].active && slots_[i].last_seen_frame < oldest_frame) {
            oldest_frame = slots_[i].last_seen_frame;
            oldest_idx = i;
        }
    }
    const int32_t pick = (free_idx >= 0) ? free_idx : oldest_idx;
    slots_[pick] = TrackSlot{};
    slots_[pick].active = true;
    slots_[pick].tid = tid;
    slots_[pick].last_seen_frame = frame_idx;
    return &slots_[pick];
}

double StageBTrackClassifier::eval_h1_trees(const double* fv) {
    using namespace stage_b_weights;
    double total = 0.0;
    for (int32_t t = 0; t < kH1NumTrees; ++t) {
        const int32_t base = kH1Offsets[t];
        int32_t node = 0;
        while (true) {
            const int32_t g = base + node;
            const int8_t fi = kH1Feature[g];
            if (fi < 0) {
                total += kH1Value[g];
                break;
            }
            const double xv = fv[fi];
            if (!std::isfinite(xv)) {
                node = kH1DefLeft[g] ? kH1Left[g] : kH1Right[g];
            } else if (xv <= kH1Threshold[g]) {
                node = kH1Left[g];
            } else {
                node = kH1Right[g];
            }
        }
    }
    return total;
}

double StageBTrackClassifier::eval_h2_class_trees(int32_t cls_k, const double* fv) {
    using namespace stage_b_weights;
    double total = 0.0;
    const int32_t t_start = cls_k * kH2TreesPerClass;
    const int32_t t_end = t_start + kH2TreesPerClass;
    for (int32_t t = t_start; t < t_end; ++t) {
        const int32_t base = kH2Offsets[t];
        int32_t node = 0;
        while (true) {
            const int32_t g = base + node;
            const int8_t fi = kH2Feature[g];
            if (fi < 0) {
                total += kH2Value[g];
                break;
            }
            const double xv = fv[fi];
            if (!std::isfinite(xv)) {
                node = kH2DefLeft[g] ? kH2Left[g] : kH2Right[g];
            } else if (xv <= kH2Threshold[g]) {
                node = kH2Left[g];
            } else {
                node = kH2Right[g];
            }
        }
    }
    return total;
}

void StageBTrackClassifier::apply(
    int32_t mode,
    int32_t frame_idx,
    float dt_s,
    int32_t num_points,
    const float* xr,
    const float* yr,
    const float* /*zr_up*/,
    const float* vr,
    const float* snr_db,
    const PointAnnotationsBuf& ann,
    const RpcEgoState& ego,
    const float* occ_log_odds,
    const RoadCorridorBuf& corridor,
    RpcTrackOutput* tracks,
    int32_t& num_tracks
) {
    if (mode == RPC_STAGE_B_OFF) {
        for (int32_t i = 0; i < num_tracks; ++i) {
            tracks[i].p_real_pct = 100;
        }
        return;
    }

    // 1. Update rolling 200-frame static background median excess SNR
    if (num_points > 0) {
        float tmp_snr[RPC_MAX_POINTS];
        int32_t n_stat = 0;
        for (int32_t i = 0; i < num_points; ++i) {
            if (ann.motion_class[i] == RPC_MOTION_STATIC) {
                tmp_snr[n_stat++] = ann.excess_snr_db[i];
            }
        }
        if (n_stat == 0) {
            for (int32_t i = 0; i < num_points; ++i) tmp_snr[i] = ann.excess_snr_db[i];
            n_stat = num_points;
        }
        const float fr_med = static_cast<float>(small_median(tmp_snr, n_stat));
        bg_ring_[bg_head_] = fr_med;
        bg_head_ = (bg_head_ + 1) % kBgWinLen;
        if (bg_len_ < kBgWinLen) bg_len_++;

        float bg_copy[kBgWinLen];
        std::memcpy(bg_copy, bg_ring_, static_cast<size_t>(bg_len_) * sizeof(float));
        bg_snr_ref_ = small_median(bg_copy, bg_len_);
    }

    // 2. Ego-warp active histories & prune stale slots
    warp_slots(ego);
    for (int32_t i = 0; i < kMaxSlots; ++i) {
        if (slots_[i].active && (frame_idx - slots_[i].last_seen_frame) > 15) {
            slots_[i].active = false;
        }
    }

    if (num_tracks <= 0) return;

    // Precompute point RCS & azimuth degrees once
    float pt_az_deg[RPC_MAX_POINTS];
    float pt_rcs[RPC_MAX_POINTS];
    for (int32_t i = 0; i < num_points; ++i) {
        pt_az_deg[i] = static_cast<float>(static_cast<double>(ann.azimuth_rad[i]) * kRadToDeg);
        const double r_safe = std::max(1.0, static_cast<double>(ann.range_m[i]));
        pt_rcs[i] = static_cast<float>(static_cast<double>(snr_db[i]) + 40.0 * std::log10(r_safe));
    }

    int32_t out_n = 0;
    for (int32_t i = 0; i < num_tracks; ++i) {
        RpcTrackOutput t = tracks[i];
        t.p_real_pct = 100;
        const bool is_conf = (t.state == RPC_TRACK_STATE_CONFIRMED || t.state == RPC_TRACK_STATE_COASTED);
        if (!is_conf) {
            tracks[out_n++] = t;
            continue;
        }

        const double r_m = std::hypot(static_cast<double>(t.x), static_cast<double>(t.y));
        const double az_deg = std::atan2(static_cast<double>(t.x), std::max(static_cast<double>(t.y), 1e-3)) * kRadToDeg;
        const double abs_az = std::fabs(az_deg);

        // Gather owned points (by assigned_track_id, fallback spatial radius for S*)
        int32_t idx_buf[RPC_MAX_POINTS];
        int32_t k_pts = 0;
        for (int32_t p = 0; p < num_points; ++p) {
            if (ann.assigned_track_id[p] == t.tid) {
                idx_buf[k_pts++] = p;
            }
        }
        if (k_pts == 0 && num_points > 0) {
            const double rad = std::max(1.25, 0.55 * static_cast<double>(std::max(t.major_size, t.minor_size)));
            const double rad2 = rad * rad;
            for (int32_t p = 0; p < num_points; ++p) {
                const double dx = static_cast<double>(xr[p]) - static_cast<double>(t.x);
                const double dy = static_cast<double>(yr[p]) - static_cast<double>(t.y);
                if (dx * dx + dy * dy <= rad2) {
                    idx_buf[k_pts++] = p;
                }
            }
        }

        const int32_t eff_npts = std::max<int32_t>(t.num_points, k_pts);
        const double wvx = static_cast<double>(t.vx) + static_cast<double>(ego.vx_right_mps);
        const double wvy = static_cast<double>(t.vy) + static_cast<double>(ego.vy_fwd_mps);
        const double wspd = std::hypot(wvx, wvy);

        double vr_meas = static_cast<double>(t.vx) * std::sin(az_deg * kDegToRad) +
                         static_cast<double>(t.vy) * std::cos(az_deg * kDegToRad);
        double ex_snr_mean = static_cast<double>(t.excess_snr_mean);
        double ex_snr_max = ex_snr_mean;
        double snr_spatial_std = 0.0;
        double rcs_p90 = ex_snr_mean + 21.8 + 40.0 * std::log10(std::max(r_m, 1.0));
        double radial_vel_spread = 0.0;
        double mp_frac = 0.0;

        if (k_pts > 0) {
            float vr_tmp[RPC_MAX_POINTS];
            float rcs_tmp[RPC_MAX_POINTS];
            double s_sum = 0.0;
            double s_max = -1e9;
            double v_sum = 0.0;
            int32_t mp_cnt = 0;
            for (int32_t q = 0; q < k_pts; ++q) {
                const int32_t pi = idx_buf[q];
                const double es = static_cast<double>(ann.excess_snr_db[pi]);
                s_sum += es;
                if (es > s_max) s_max = es;
                vr_tmp[q] = vr[pi];
                v_sum += static_cast<double>(vr[pi]);
                rcs_tmp[q] = pt_rcs[pi];
                if (ann.multipath_flag[pi] > 0) mp_cnt++;
            }
            ex_snr_mean = s_sum / static_cast<double>(k_pts);
            ex_snr_max = s_max;
            mp_frac = static_cast<double>(mp_cnt) / static_cast<double>(k_pts);
            vr_meas = small_median(vr_tmp, k_pts);
            std::sort(rcs_tmp, rcs_tmp + k_pts);
            const double p90_pos = 0.90 * static_cast<double>(k_pts - 1);
            const int32_t lo_i = static_cast<int32_t>(std::floor(p90_pos));
            const int32_t hi_i = std::min(k_pts - 1, lo_i + 1);
            const double frac = p90_pos - static_cast<double>(lo_i);
            rcs_p90 = static_cast<double>(rcs_tmp[lo_i]) * (1.0 - frac) + static_cast<double>(rcs_tmp[hi_i]) * frac;

            if (k_pts >= 2) {
                double s_var = 0.0;
                const double v_mean = v_sum / static_cast<double>(k_pts);
                double v_var = 0.0;
                for (int32_t q = 0; q < k_pts; ++q) {
                    const int32_t pi = idx_buf[q];
                    const double ds = static_cast<double>(ann.excess_snr_db[pi]) - ex_snr_mean;
                    s_var += ds * ds;
                    const double dv = static_cast<double>(vr[pi]) - v_mean;
                    v_var += dv * dv;
                }
                snr_spatial_std = std::sqrt(s_var / static_cast<double>(k_pts));
                radial_vel_spread = std::sqrt(v_var / static_cast<double>(k_pts));
            }
        }

        // Update per-tid history slot
        TrackSlot* sl = find_or_alloc_slot(t.tid, frame_idx);
        if (sl->obs_count == 0) {
            sl->birth_x_w = static_cast<double>(t.x);
            sl->birth_y_w = static_cast<double>(t.y);
            sl->prev_x = static_cast<double>(t.x);
            sl->prev_y = static_cast<double>(t.y);
            sl->prev_vx = static_cast<double>(t.vx);
            sl->prev_vy = static_cast<double>(t.vy);
            sl->prev_r = r_m;
            sl->last_seen_frame = frame_idx;
        } else {
            const int32_t df = std::max<int32_t>(1, frame_idx - sl->last_seen_frame);
            const double step_dt = std::max(0.01, static_cast<double>(dt_s)) * static_cast<double>(df);
            const double pred_x = sl->prev_x + sl->prev_vx * step_dt;
            const double pred_y = sl->prev_y + sl->prev_vy * step_dt;
            const double p_err = std::hypot(static_cast<double>(t.x) - pred_x, static_cast<double>(t.y) - pred_y);
            sl->pred_err_ema_m = (sl->cum_dt_s > 0.0) ? (0.30 * p_err + 0.70 * sl->pred_err_ema_m) : p_err;

            sl->cum_path_len_m += std::hypot(static_cast<double>(t.x) - sl->prev_x, static_cast<double>(t.y) - sl->prev_y);
            sl->cum_dr_meas_m += (r_m - sl->prev_r);
            sl->cum_dr_dop_m += vr_meas * step_dt;
            sl->cum_dt_s += step_dt;

            sl->prev_x = static_cast<double>(t.x);
            sl->prev_y = static_cast<double>(t.y);
            sl->prev_vx = static_cast<double>(t.vx);
            sl->prev_vy = static_cast<double>(t.vy);
            sl->prev_r = r_m;
            sl->last_seen_frame = frame_idx;
        }

        sl->max_pts = std::max(sl->max_pts, eff_npts);
        sl->snr_ring[sl->ring_head] = static_cast<float>(ex_snr_mean);
        sl->pts_ring[sl->ring_head] = static_cast<float>(eff_npts);
        sl->wspd_ring[sl->ring_head] = static_cast<float>(wspd);
        sl->ring_head = (sl->ring_head + 1) % kHistLen;
        if (sl->ring_len < kHistLen) sl->ring_len++;

        const double npts_mean = ring_mean(sl->pts_ring, sl->ring_len);
        const double npts_std = ring_std(sl->pts_ring, sl->ring_len);
        const double npts_rnorm = npts_mean / std::max(expected_car_points(r_m), 1.0);
        const double snr_temp_std = ring_std(sl->snr_ring, sl->ring_len);
        const double wspd_std = ring_std(sl->wspd_ring, sl->ring_len);
        const double snr_bg_margin = ex_snr_mean - bg_snr_ref_;

        const double maj = std::max(0.1, static_cast<double>(std::max(t.major_size, t.minor_size)));
        const double min_s = std::max(0.1, static_cast<double>(std::min(t.major_size, t.minor_size)));
        const double area = maj * min_s;
        const double aspect = maj / std::max(min_s, 0.2);
        const double density = npts_mean / std::max(area, 0.25);

        const double dop_geom_err = (sl->cum_dt_s >= 0.15)
                                        ? (std::fabs(sl->cum_dr_meas_m - sl->cum_dr_dop_m) / std::max(sl->cum_dt_s, 0.25))
                                        : 0.0;
        const double world_disp = std::hypot(static_cast<double>(t.x) - sl->birth_x_w, static_cast<double>(t.y) - sl->birth_y_w);
        const double straightness = (sl->cum_path_len_m >= 0.25) ? std::min(1.0, world_disp / sl->cum_path_len_m) : 1.0;
        const double hit_rate = std::min(1.0, static_cast<double>(std::max(t.hits, 1)) / static_cast<double>(std::max(t.age_frames, 1)));

        // Brighter same-range/same-Doppler reflector (sidelobe feature)
        double brighter_dsnr = 0.0;
        for (int32_t p = 0; p < num_points; ++p) {
            if (std::fabs(static_cast<double>(ann.range_m[p]) - r_m) <= 1.2 &&
                std::fabs(static_cast<double>(vr[p]) - vr_meas) <= 0.65 &&
                std::fabs(static_cast<double>(pt_az_deg[p]) - az_deg) >= 8.0) {
                const double ds = static_cast<double>(ann.excess_snr_db[p]) - ex_snr_max;
                if (ds > brighter_dsnr) brighter_dsnr = ds;
            }
        }

        // Corridor zone, d_lat, and DOGMa occupancy under track
        int32_t yb = static_cast<int32_t>(std::lround(static_cast<double>(t.y))) - 1;
        yb = std::max(0, std::min(RPC_N_Y_BINS - 1, yb));
        const double d_lat_c = std::fabs(static_cast<double>(t.x) - static_cast<double>(corridor.x_center_m[yb]));
        const int32_t gx = static_cast<int32_t>(std::floor((static_cast<double>(t.x) - static_cast<double>(kGridXMin)) / static_cast<double>(kGridCellSize)));
        const int32_t gy = static_cast<int32_t>(std::floor((static_cast<double>(t.y) - static_cast<double>(kGridYMin)) / static_cast<double>(kGridCellSize)));
        double scene_zone = 0.0;
        double dogma_occ = 0.0;
        if (gy >= 0 && gy < RPC_GRID_NY && gx >= 0 && gx < RPC_GRID_NX) {
            scene_zone = static_cast<double>(corridor.zone_grid[gy * RPC_GRID_NX + gx]);
            if (occ_log_odds != nullptr) {
                const int32_t y0 = std::max(0, gy - 1);
                const int32_t y1 = std::min(RPC_GRID_NY - 1, gy + 1);
                const int32_t x0 = std::max(0, gx - 1);
                const int32_t x1 = std::min(RPC_GRID_NX - 1, gx + 1);
                double max_lo = -10.0;
                for (int32_t yy = y0; yy <= y1; ++yy) {
                    for (int32_t xx = x0; xx <= x1; ++xx) {
                        const double lo = static_cast<double>(occ_log_odds[yy * RPC_GRID_NX + xx]);
                        if (lo > max_lo) max_lo = lo;
                    }
                }
                dogma_occ = sigmoid_d(max_lo);
            }
        }

        // Assemble exact 30-feature vector matching `track_classifier_weights.hpp` order!
        const double fv[30] = {
            static_cast<double>(sl->max_pts),  // 0: num_points_max
            npts_rnorm,                        // 1: num_points_range_norm
            npts_std,                          // 2: num_points_std
            density,                           // 3: point_density
            maj,                               // 4: major_size_m
            min_s,                             // 5: minor_size_m
            area,                              // 6: area_m2
            aspect,                            // 7: aspect_ratio
            ex_snr_mean,                       // 8: excess_snr_mean_db
            ex_snr_max,                        // 9: excess_snr_max_db
            snr_spatial_std,                   // 10: snr_spatial_std_db
            snr_temp_std,                      // 11: snr_temporal_std_db
            snr_bg_margin,                     // 12: snr_above_bg_margin_db
            rcs_p90,                           // 13: rcs_proxy_p90_db
            wspd,                              // 14: world_speed_mps
            wspd_std,                          // 15: world_speed_std_mps
            world_disp,                        // 16: world_displacement_m
            straightness,                      // 17: straightness_ratio
            radial_vel_spread,                 // 18: radial_vel_spread_mps
            dop_geom_err,                      // 19: doppler_geom_err_mps
            sl->pred_err_ema_m,                // 20: pred_pos_err_ema_m
            hit_rate,                          // 21: hit_rate
            static_cast<double>(t.existence_prob),  // 22: existence_prob
            r_m,                               // 23: range_m
            abs_az,                            // 24: abs_azimuth_deg
            d_lat_c,                           // 25: d_lat_road_center_m
            scene_zone,                        // 26: scene_zone
            dogma_occ,                         // 27: dogma_occ_under
            mp_frac,                           // 28: multipath_tag_frac
            brighter_dsnr                      // 29: brighter_same_range_dsnr_db
        };

        const double raw_l1 = eval_h1_trees(fv);
        double raw_l2[4];
        for (int32_t k = 0; k < 4; ++k) raw_l2[k] = eval_h2_class_trees(k, fv);

        if (sl->obs_count == 0) {
            sl->obs_count = 1;
            sl->ema_logit_real = raw_l1;
            for (int32_t k = 0; k < 4; ++k) sl->ema_cls_logits[k] = raw_l2[k];
        } else {
            sl->obs_count++;
            sl->ema_logit_real = (1.0 - stage_b_weights::kH1Alpha) * sl->ema_logit_real + stage_b_weights::kH1Alpha * raw_l1;
            for (int32_t k = 0; k < 4; ++k) {
                sl->ema_cls_logits[k] = (1.0 - stage_b_weights::kH2Alpha) * sl->ema_cls_logits[k] + stage_b_weights::kH2Alpha * raw_l2[k];
            }
        }

        const double p_real = sigmoid_d(sl->ema_logit_real);
        t.p_real_pct = std::max(0, std::min(100, static_cast<int32_t>(std::lround(100.0 * p_real))));

        // Hard physical safety interlock: NEVER delete strong IN_PATH or HARD_GUARD tracks
        bool in_path_shield = (t.adas_zone == RPC_ADAS_ZONE_IN_PATH) &&
                              (t.excess_snr_mean >= stage_b_weights::kHardInPathMinSnrDb || t.is_stationary != 0);
        if (!in_path_shield) {
            for (int32_t si = 0; si < corridor.num_structures; ++si) {
                const RpcSceneStructure& s = corridor.structures[si];
                if (s.label == RPC_STRUCT_HARD_GUARD) {
                    const double d = std::hypot(static_cast<double>(t.x) - static_cast<double>(s.cx_m),
                                                static_cast<double>(t.y) - static_cast<double>(s.cy_m));
                    if (d <= std::max(2.0, 0.6 * static_cast<double>(s.l_maj_m))) {
                        in_path_shield = true;
                        break;
                    }
                }
            }
        }

        const bool eligible_veto = stage_b_weights::kH1DynamicOnlyVeto
                                       ? (t.is_stationary == 0)
                                       : ((t.is_stationary == 0) || (t.class_hint == RPC_CLASS_STATIC_HAZARD));
        const bool would_veto = eligible_veto &&
                                (sl->obs_count >= stage_b_weights::kH1MinVetoFrames) &&
                                (p_real < stage_b_weights::kH1TauRealVeto);

        if (would_veto && !in_path_shield && mode == RPC_STAGE_B_ACTIVE) {
            continue;  // Suppress dynamic ghost track!
        }

        // Head 2: Upgrade dynamic tracks to 4 finer classes (CAR, TRUCK_BUS, TWO_WHEELER, PEDESTRIAN)
        if (t.is_stationary == 0) {
            const double mx = std::max(std::max(sl->ema_cls_logits[0], sl->ema_cls_logits[1]),
                                       std::max(sl->ema_cls_logits[2], sl->ema_cls_logits[3]));
            double ex[4];
            double esum = 0.0;
            for (int32_t k = 0; k < 4; ++k) {
                const double z = std::max(-30.0, std::min(30.0, sl->ema_cls_logits[k] - mx));
                ex[k] = std::exp(z);
                esum += ex[k];
            }
            int32_t best_k = 0;
            for (int32_t k = 1; k < 4; ++k) {
                if (ex[k] > ex[best_k]) best_k = k;
            }
            const int32_t best_conf = static_cast<int32_t>(std::lround(100.0 * (ex[best_k] / esum)));
            if (best_conf >= stage_b_weights::kH2MinConfPct) {
                static constexpr int32_t kClsMap[4] = {
                    RPC_CLASS_CAR,
                    RPC_CLASS_TRUCK_BUS,
                    RPC_CLASS_TWO_WHEELER,
                    RPC_CLASS_PEDESTRIAN
                };
                t.class_hint = kClsMap[best_k];
                t.class_confidence_pct = best_conf;
            }
        }

        tracks[out_n++] = t;
    }

    num_tracks = out_n;
}

}  // namespace rpc
