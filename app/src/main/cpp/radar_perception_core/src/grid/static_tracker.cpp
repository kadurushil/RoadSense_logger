/**
 * ========================================================================================
 * Stage 2A-S: Static Obstacle Tracker & VRU Promotion Impl (`src/grid/static_tracker.cpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Clusters non-structural static occupancy cells (`obstacle_cand_mask`), separates
 *   residual guardrails from real road obstacles, applies a Two-Tier Safety Gate (never
 *   dropping in-path obstacles <= 2.2 m), maintains persistent world-anchored `S10001+`
 *   static tracks, and detects perpendicular zero-Doppler VRUs via cross-cell motion.
 *
 * HOW IT WORKS:
 *   1. Gap-bridging BFS connected components (`extract_ccl_grid`).
 *   2. Residual guardrail classification (feeds left/right wall X accumulators) + Two-Tier
 *      Safety Gate (unconditional protection inside corridor center; stricter outer gate).
 *   3. Gathers raw point indices via zero-malloc singly-linked lists (`cell_pt_head_`/`pt_next_`).
 *   4. Nearest-neighbor S10001+ association with EMA position/size/SNR smoothing.
 *   5. Cross-cell VRU promotion: when a small road-zone static object walks laterally across
 *      grid cells at low ego speed, emits a `StaticPromotion` seed and clears DOGMa cells
 *      for a clean `S10001+` -> `D1..` handoff.
 *   6. Spawns new static slots for unmatched detections and coasts confirmed ones briefly.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/grid/static_tracker.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.grid`
 * ========================================================================================
 */

#include "static_tracker.hpp"
#include "grid_constants.hpp"
#include "tuning_params.hpp"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace rpc {

/** Clears all active static track slots and resets ID generator to `RPC_STATIC_TID_START` (10001). */
void StaticObjectTracker::reset() {
    num_static_tracks_ = 0;
    next_static_tid_ = RPC_STATIC_TID_START;
}

/**
 * Applies forward SE(2) ego-motion warp to both current positions `(x, y)` and warped
 * birth anchors `(init_x_warped, init_y_warped)` used to measure true cross-cell VRU drift.
 */
void StaticObjectTracker::warp_ego(double dx, double dy, double dyaw) {
    const double c = std::cos(dyaw);
    const double s = std::sin(dyaw);
    for (int32_t i = 0; i < num_static_tracks_; ++i) {
        StaticTrackSlot& st = static_tracks_[i];
        warp_xy_forward(st.x, st.y, dx, dy, c, s, st.x, st.y);
        warp_xy_forward(st.init_x_warped, st.init_y_warped, dx, dy, c, s, st.init_x_warped, st.init_y_warped);
    }
}

/**
 * Runs one Stage 2A-S static tracking frame using pre-allocated `ccl_ws` and `comp_pt_pool_`.
 * Writes confirmed `S10001+` tracks to `out_static_tracks`, lateral VRU handoff seeds to
 * `out_promotions`, and back-writes `assigned_track_id` into `annotations`.
 */
void StaticObjectTracker::update(
    const uint8_t* obstacle_cand_mask,
    float* log_odds,
    float* hits,
    const float* snr_mean,
    uint8_t* cell_class,
    const RoadCorridorBuf& corridor,
    double hard_inner_gate_m,
    const int32_t* cell_pt_head,
    const int32_t* pt_next,
    PointAnnotationsBuf& annotations,
    const RpcEgoState& ego,
    double ego_spd_mps,
    float dt_s,
    CclWorkspace& ccl_ws,
    double* left_walls,
    int32_t& n_left_walls,
    double* right_walls,
    int32_t& n_right_walls,
    RpcTrackOutput* out_static_tracks,
    int32_t& out_num_static_tracks,
    StaticPromotion* out_promotions,
    int32_t& out_num_promotions
) {
    const OccupancyGridTuning& t = kTuning.grid;
    out_num_static_tracks = 0;
    out_num_promotions = 0;

    // 1. Gap-bridging CCL over remaining obstacle candidate cells (default dy=2, dx=1 -> +-1.0m x +-0.5m)
    extract_ccl_grid(obstacle_cand_mask, t.static_ccl_dy_rad, t.static_ccl_dx_rad, ccl_ws);

    // 2. Separate residual guardrails from static obstacles & apply Two-Tier Safety Gate
    ObsDetection obs_dets[RPC_MAX_STATIC_TRACKS];
    int32_t num_obs_dets = 0;
    int32_t pt_pool_cursor = 0;

    for (int32_t c = 0; c < ccl_ws.num_components; ++c) {
        const int32_t sz = ccl_ws.comp_size[c];
        const int32_t* cells = ccl_ws.cells + ccl_ws.comp_offset[c];

        double sum_xw = 0.0, sum_yw = 0.0, sum_w = 0.0, sum_snr = 0.0;
        double min_x = std::numeric_limits<double>::infinity();
        double max_x = -std::numeric_limits<double>::infinity();
        double min_y = std::numeric_limits<double>::infinity();
        double max_y = -std::numeric_limits<double>::infinity();
        double max_lo = 0.0;

        for (int32_t k = 0; k < sz; ++k) {
            const int32_t idx = cells[k];
            const int iy = idx / RPC_GRID_NX;
            const int ix = idx - iy * RPC_GRID_NX;
            const double xm = grid_cell_center_x(ix);
            const double ym = grid_cell_center_y(iy);
            const double w = std::max(0.1, static_cast<double>(log_odds[idx]));
            sum_xw += xm * w;
            sum_yw += ym * w;
            sum_w += w;
            sum_snr += static_cast<double>(snr_mean[idx]);
            if (xm < min_x) min_x = xm;
            if (xm > max_x) max_x = xm;
            if (ym < min_y) min_y = ym;
            if (ym > max_y) max_y = ym;
            if (w > max_lo) max_lo = w;
        }

        const double cx_m = sum_xw / sum_w;
        const double cy_m = sum_yw / sum_w;
        const double span_x = (max_x - min_x) + kGridCellSize;
        const double span_y = (max_y - min_y) + kGridCellSize;
        const double mean_ex_snr = sum_snr / static_cast<double>(sz);

        // Residual guardrail / roadside facade ridge heuristic
        if (span_y >= t.guardrail_min_span_y_m &&
            span_x <= t.guardrail_max_span_x_m &&
            std::fabs(cx_m) >= t.guardrail_min_abs_x_m &&
            std::fabs(cx_m) <= t.guardrail_max_abs_x_m) {
            for (int32_t k = 0; k < sz; ++k) cell_class[cells[k]] = RPC_CLUTTER_GUARDRAIL;
            if (cx_m < 0.0) {
                if (n_left_walls < RPC_MAX_STRUCTURES * 2) left_walls[n_left_walls++] = cx_m;
            } else {
                if (n_right_walls < RPC_MAX_STRUCTURES * 2) right_walls[n_right_walls++] = cx_m;
            }
            continue;
        }

        // Two-Tier Safety Gate: in-path obstacles (<= 2.2 m) are protected unconditionally
        const int b_idx = clamp_i(rint_to_int(cy_m) - 1, 0, RPC_N_Y_BINS - 1);
        const double xc_here = static_cast<double>(corridor.x_center_m[b_idx]);
        double min_d_c = std::numeric_limits<double>::infinity();
        for (int32_t k = 0; k < sz; ++k) {
            const int ix = cells[k] % RPC_GRID_NX;
            const double d = std::fabs(grid_cell_center_x(ix) - xc_here);
            if (d < min_d_c) min_d_c = d;
        }
        const bool in_path = (min_d_c <= hard_inner_gate_m);
        if (max_lo < (in_path ? t.two_tier_lo_inpath : t.two_tier_lo_outer)) continue;

        if (!in_path) {
            const int c_iy = clamp_i(world_to_iy(cy_m), 0, RPC_GRID_NY - 1);
            const int c_ix = clamp_i(world_to_ix(cx_m), 0, RPC_GRID_NX - 1);
            const uint8_t z_here = corridor.zone_grid[c_iy * RPC_GRID_NX + c_ix];
            if (z_here == RPC_ZONE_BEYOND_STRUCTURE || std::fabs(cx_m - xc_here) > t.open_road_max_dx_m) {
                continue;
            }
            if (z_here == RPC_ZONE_ROAD_BOUNDARY && sz <= 2 && mean_ex_snr < t.weak_bnd_max_snr_db) {
                double h_sum = 0.0;
                for (int32_t k = 0; k < sz; ++k) h_sum += static_cast<double>(hits[cells[k]]);
                if (h_sum / static_cast<double>(sz) <= t.weak_bnd_max_hits) {
                    continue;
                }
            }
        }

        if (!in_path && sz == 1 && mean_ex_snr < t.single_cell_min_snr_db) {
            cell_class[cells[0]] = RPC_CLUTTER_NOISE;
            continue;
        }

        if (num_obs_dets >= RPC_MAX_STATIC_TRACKS) continue;

        // Gather current-frame raw point indices via reverse singly-linked list (O(points_in_comp))
        const int32_t pt_off = pt_pool_cursor;
        for (int32_t k = 0; k < sz; ++k) {
            for (int32_t p_i = cell_pt_head[cells[k]]; p_i >= 0; p_i = pt_next[p_i]) {
                if (pt_pool_cursor < RPC_MAX_POINTS) {
                    comp_pt_pool_[pt_pool_cursor++] = p_i;
                }
            }
        }

        ObsDetection& d = obs_dets[num_obs_dets++];
        d.x = cx_m;
        d.y = cy_m;
        d.major = std::max({span_x, span_y, 0.8});
        d.minor = std::max(std::min(span_x, span_y), 0.6);
        d.ori = (span_y >= span_x) ? 0.0 : 90.0;
        d.snr = mean_ex_snr;
        d.pt_offset = pt_off;
        d.pt_count = pt_pool_cursor - pt_off;
        d.cell_offset = ccl_ws.comp_offset[c];
        d.cell_count = sz;
    }

    // 3. World-Anchored S* ID Association + Cross-Cell Motion Promotion (zero-Doppler VRUs)
    uint8_t matched_det[RPC_MAX_STATIC_TRACKS]{};
    StaticTrackSlot surviving[RPC_MAX_STATIC_TRACKS];
    int32_t num_surviving = 0;

    for (int32_t i = 0; i < num_static_tracks_; ++i) {
        StaticTrackSlot st = static_tracks_[i];
        int32_t best_j = -1;
        double best_d = t.assoc_max_dist_m;
        for (int32_t j = 0; j < num_obs_dets; ++j) {
            if (matched_det[j] != 0) continue;
            const double d = std::hypot(st.x - obs_dets[j].x, st.y - obs_dets[j].y);
            if (d < best_d) {
                best_d = d;
                best_j = j;
            }
        }

        if (best_j >= 0) {
            matched_det[best_j] = 1;
            const ObsDetection& det = obs_dets[best_j];
            st.x = t.pos_ema_alpha * det.x + (1.0 - t.pos_ema_alpha) * st.x;
            st.y = t.pos_ema_alpha * det.y + (1.0 - t.pos_ema_alpha) * st.y;
            st.major_size = t.size_ema_alpha * det.major + (1.0 - t.size_ema_alpha) * st.major_size;
            st.minor_size = t.size_ema_alpha * det.minor + (1.0 - t.size_ema_alpha) * st.minor_size;
            st.orientation_deg = det.ori;
            st.excess_snr_mean = t.snr_ema_alpha * det.snr + (1.0 - t.snr_ema_alpha) * st.excess_snr_mean;
            st.age += 1;
            st.hits += 1;
            st.misses = 0;

            // Cross-Cell Motion Promotion (perpendicular zero-Doppler crossing target at slow ego speed)
            if (!st.promoted &&
                st.age >= t.promo_min_age &&
                st.hits >= t.promo_min_hits &&
                st.major_size < t.promo_max_major_m &&
                det.major < t.promo_max_major_m &&
                best_d <= t.promo_max_match_dist_m) {
                if (ego_spd_mps <= t.promo_max_ego_spd_mps &&
                    st.y >= t.promo_min_y_m &&
                    st.y <= t.promo_max_y_m) {
                    const int b_idx_p = clamp_i(rint_to_int(st.y) - 1, 0, RPC_N_Y_BINS - 1);
                    const double xc_p = static_cast<double>(corridor.x_center_m[b_idx_p]);
                    const int g_ix_p = world_to_ix(st.x);
                    const int g_iy_p = world_to_iy(st.y);
                    const bool in_road_zone =
                        grid_in_bounds(g_iy_p, g_ix_p) &&
                        (corridor.zone_grid[g_iy_p * RPC_GRID_NX + g_ix_p] == RPC_ZONE_DRIVABLE_ROAD) &&
                        (cell_class[g_iy_p * RPC_GRID_NX + g_ix_p] == RPC_CLUTTER_OBJECT);
                    if (in_road_zone && std::fabs(st.x - xc_p) <= t.promo_max_d_center_m) {
                        const double disp_x = st.x - st.init_x_warped;
                        const double disp_y = st.y - st.init_y_warped;
                        const double disp_tot = std::hypot(disp_x, disp_y);
                        const double elapsed = std::max(static_cast<double>(st.age) * static_cast<double>(dt_s), 0.25);
                        const double vx_est = disp_x / elapsed;
                        const double vy_est = disp_y / elapsed;
                        const double spd_est = disp_tot / elapsed;
                        if (std::fabs(disp_x) >= t.promo_min_disp_x_m &&
                            std::fabs(vx_est) >= t.promo_min_vx_mps &&
                            std::fabs(disp_x) >= t.promo_lat_dom_ratio * std::fabs(disp_y) &&
                            spd_est >= t.promo_min_spd_mps &&
                            spd_est <= t.promo_max_spd_mps) {
                            if (out_num_promotions < RPC_MAX_STATIC_TRACKS) {
                                out_promotions[out_num_promotions++] = {st.x, st.y, vx_est, vy_est};
                            }
                            st.promoted = true;
                            // Clean S* -> D* handoff: clear underlying DOGMa cells & stop emitting S*
                            for (int32_t k = 0; k < det.cell_count; ++k) {
                                const int32_t cidx = ccl_ws.cells[det.cell_offset + k];
                                log_odds[cidx] = 0.0f;
                                hits[cidx] = 0.0f;
                            }
                            continue;
                        }
                    }
                }
            }

            // Write S* track ownership back to raw points
            for (int32_t k = 0; k < det.pt_count; ++k) {
                const int32_t p_i = comp_pt_pool_[det.pt_offset + k];
                annotations.assigned_track_id[p_i] = st.tid;
                annotations.clutter_hint[p_i] = RPC_CLUTTER_OBJECT;
            }

            if (num_surviving < RPC_MAX_STATIC_TRACKS) surviving[num_surviving++] = st;

            if (st.hits >= t.confirm_hits && out_num_static_tracks < RPC_MAX_STATIC_TRACKS) {
                RpcTrackOutput tr{};
                tr.tid = st.tid;
                tr.x = static_cast<float>(st.x);
                tr.y = static_cast<float>(st.y);
                tr.vx = -ego.vx_right_mps;
                tr.vy = -ego.vy_fwd_mps;
                tr.major_size = static_cast<float>(st.major_size);
                tr.minor_size = static_cast<float>(st.minor_size);
                tr.orientation_deg = static_cast<float>(st.orientation_deg);
                tr.state = RPC_TRACK_STATE_CONFIRMED;
                tr.is_stationary = 1;
                tr.existence_prob = static_cast<float>(std::min(0.99, 0.5 + 0.08 * static_cast<double>(st.hits)));
                tr.confidence_pct = std::min(100, 45 + st.hits * 8);
                tr.num_points = det.pt_count;
                tr.excess_snr_mean = static_cast<float>(st.excess_snr_mean);
                tr.class_hint = RPC_CLASS_STATIC_OBSTACLE;
                tr.age_frames = st.age;
                tr.hits = st.hits;
                tr.misses = 0;
                out_static_tracks[out_num_static_tracks++] = tr;
            }
        } else {
            // Missed frame: coast confirmed S* briefly unless underlying cell became clutter/beyond-wall
            st.misses += 1;
            st.age += 1;
            const int g_ix = world_to_ix(st.x);
            const int g_iy = world_to_iy(st.y);
            bool reclassified = false;
            if (grid_in_bounds(g_iy, g_ix)) {
                const int idx = g_iy * RPC_GRID_NX + g_ix;
                const uint8_t cc = cell_class[idx];
                if (cc == RPC_CLUTTER_FOLIAGE || cc == RPC_CLUTTER_OVERHEAD_SIGN ||
                    cc == RPC_CLUTTER_GUARDRAIL || cc == RPC_CLUTTER_BUILDING ||
                    corridor.zone_grid[idx] == RPC_ZONE_BEYOND_STRUCTURE) {
                    reclassified = true;
                }
            }
            const int32_t max_miss = (st.hits >= t.confirm_hits) ? t.max_miss_confirmed : t.max_miss_tentative;
            if (!reclassified &&
                st.misses <= max_miss &&
                std::fabs(st.x) <= t.survive_max_abs_x_m &&
                st.y >= t.survive_min_y_m &&
                st.y <= kGridYMax) {
                if (num_surviving < RPC_MAX_STATIC_TRACKS) surviving[num_surviving++] = st;
                if (st.hits >= t.confirm_hits &&
                    st.misses <= t.max_miss_coast_emit &&
                    out_num_static_tracks < RPC_MAX_STATIC_TRACKS) {
                    RpcTrackOutput tr{};
                    tr.tid = st.tid;
                    tr.x = static_cast<float>(st.x);
                    tr.y = static_cast<float>(st.y);
                    tr.vx = -ego.vx_right_mps;
                    tr.vy = -ego.vy_fwd_mps;
                    tr.major_size = static_cast<float>(st.major_size);
                    tr.minor_size = static_cast<float>(st.minor_size);
                    tr.orientation_deg = static_cast<float>(st.orientation_deg);
                    tr.state = RPC_TRACK_STATE_CONFIRMED;
                    tr.is_stationary = 1;
                    tr.existence_prob = static_cast<float>(
                        std::max(0.45, std::min(0.95, 0.5 + 0.06 * st.hits - 0.08 * st.misses))
                    );
                    tr.confidence_pct = std::max(40, std::min(95, 45 + st.hits * 8 - st.misses * 8));
                    tr.num_points = 0;
                    tr.excess_snr_mean = static_cast<float>(st.excess_snr_mean);
                    tr.class_hint = RPC_CLASS_STATIC_OBSTACLE;
                    tr.age_frames = st.age;
                    tr.hits = st.hits;
                    tr.misses = st.misses;
                    out_static_tracks[out_num_static_tracks++] = tr;
                }
            }
        }
    }

    // 4. Spawn new static track slots for unmatched obstacle components
    for (int32_t j = 0; j < num_obs_dets; ++j) {
        if (matched_det[j] != 0 || num_surviving >= RPC_MAX_STATIC_TRACKS) continue;
        const int32_t tid = next_static_tid_++;
        if (next_static_tid_ > 19999) next_static_tid_ = RPC_STATIC_TID_START;

        const ObsDetection& det = obs_dets[j];
        StaticTrackSlot st{};
        st.tid = tid;
        st.x = det.x;
        st.y = det.y;
        st.init_x_warped = det.x;
        st.init_y_warped = det.y;
        st.major_size = det.major;
        st.minor_size = det.minor;
        st.orientation_deg = det.ori;
        st.excess_snr_mean = det.snr;
        st.age = 1;
        st.hits = 1;
        st.misses = 0;
        st.promoted = false;
        surviving[num_surviving++] = st;

        for (int32_t k = 0; k < det.pt_count; ++k) {
            const int32_t p_i = comp_pt_pool_[det.pt_offset + k];
            annotations.assigned_track_id[p_i] = tid;
            annotations.clutter_hint[p_i] = RPC_CLUTTER_OBJECT;
        }
    }

    num_static_tracks_ = num_surviving;
    for (int32_t i = 0; i < num_surviving; ++i) {
        static_tracks_[i] = surviving[i];
    }
}

}  // namespace rpc
