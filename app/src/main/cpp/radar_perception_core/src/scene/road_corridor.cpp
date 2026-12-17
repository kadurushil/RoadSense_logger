#include "road_corridor.hpp"
#include "../grid/grid_constants.hpp"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>

namespace rpc {

void SceneStructureAnalyzer::reset() {
    classifier_.reset();
    kappa_ema_ = 0.0;
    left_width_ema_ = 5.0;
    right_width_ema_ = 5.0;
    drivable_len_smooth_ = 30.0;
    const float nan_f = std::numeric_limits<float>::quiet_NaN();
    for (int i = 0; i < RPC_N_Y_BINS; ++i) {
        x_left_smooth_[i] = nan_f;
        x_right_smooth_[i] = nan_f;
        left_miss_cnt_[i] = 0;
        right_miss_cnt_[i] = 0;
    }
    std::memset(last_zone_grid_, RPC_ZONE_DRIVABLE_ROAD, sizeof(last_zone_grid_));
    std::memset(warped_zone_grid_, RPC_ZONE_DRIVABLE_ROAD, sizeof(warped_zone_grid_));
}

const uint8_t* SceneStructureAnalyzer::get_warped_zone_grid(const RpcEgoState& ego) {
    const double dx = static_cast<double>(ego.delta_x_m);
    const double dy = static_cast<double>(ego.delta_y_m);
    const double dyaw = static_cast<double>(ego.delta_yaw_rad);
    if (ego.is_standstill != 0 ||
        (std::fabs(dx) < 1e-4 && std::fabs(dy) < 1e-4 && std::fabs(dyaw) < 1e-5)) {
        return last_zone_grid_;
    }

    const double c = std::cos(dyaw);
    const double s = std::sin(dyaw);
    for (int iy = 0; iy < RPC_GRID_NY; ++iy) {
        const double gy = grid_cell_center_y(iy);
        const int row_dst = iy * RPC_GRID_NX;
        for (int ix = 0; ix < RPC_GRID_NX; ++ix) {
            const double gx = grid_cell_center_x(ix);
            const double x_old = gx * c - gy * s + dx;
            const double y_old = gx * s + gy * c + dy;
            const int src_ix = rint_to_int((x_old - kGridXMin) * kGridInvCellSize - 0.5);
            const int src_iy = rint_to_int((y_old - kGridYMin) * kGridInvCellSize - 0.5);
            if (grid_in_bounds(src_iy, src_ix)) {
                warped_zone_grid_[row_dst + ix] = last_zone_grid_[src_iy * RPC_GRID_NX + src_ix];
            } else {
                warped_zone_grid_[row_dst + ix] = RPC_ZONE_DRIVABLE_ROAD;
            }
        }
    }
    return warped_zone_grid_;
}

void SceneStructureAnalyzer::analyze(
    uint8_t* obstacle_cand_mask,
    const float* log_odds,
    const float* hits,
    const float* snr_mean,
    const float* snr_var,
    uint8_t* cell_class,
    const RpcEgoState& ego,
    CclWorkspace& ccl_ws,
    RoadCorridorBuf& corridor,
    double* out_left_walls,
    int32_t& out_num_left_walls,
    double* out_right_walls,
    int32_t& out_num_right_walls
) {
    // 1. Curvature-predicted ego centerline x_c(y) (parabolic <=30m, tangent-linear >30m)
    const double ego_spd = std::hypot(static_cast<double>(ego.vx_right_mps), static_cast<double>(ego.vy_fwd_mps));
    const double yaw_r = static_cast<double>(ego.yaw_rate_radps);
    if (ego.is_standstill == 0 && ego_spd >= 2.0 && std::fabs(yaw_r) >= 0.04) {
        const double raw_kappa = clamp_d(
            yaw_r / std::max(ego_spd, 4.5),
            -0.015, 0.015
        );
        kappa_ema_ = 0.15 * raw_kappa + 0.85 * kappa_ema_;
    } else {
        kappa_ema_ *= 0.78;
        if (std::fabs(kappa_ema_) < 1e-4) kappa_ema_ = 0.0;
    }

    for (int b = 0; b < RPC_N_Y_BINS; ++b) {
        const float yb = static_cast<float>(b + 1);
        corridor.y_bins_m[b] = yb;
        corridor.x_center_m[b] = static_cast<float>(corridor_center_x(kappa_ema_, static_cast<double>(yb)));
    }

    // 2. Disjoint 5-class architectural classification (BUILDING, WALL, FOLIAGE_CURB, POLE_EXEMPT, HARD_GUARD, ROAD_OBJECT)
    classifier_.classify(
        obstacle_cand_mask, log_odds, hits, snr_mean, snr_var, nullptr,
        ego, kappa_ema_, ccl_ws, cell_class,
        wall_mask_, bldg_mask_, foliage_curb_mask_,
        corridor.structures, corridor.num_structures,
        out_left_walls, out_num_left_walls,
        out_right_walls, out_num_right_walls
    );

    // 3. Row-by-row outward free-space ray-cast from curved centerline
    const float nan_f = std::numeric_limits<float>::quiet_NaN();
    for (int b = 0; b < RPC_N_Y_BINS; ++b) {
        const double y_m = static_cast<double>(corridor.y_bins_m[b]);
        const double xc = static_cast<double>(corridor.x_center_m[b]);
        const int iy0 = std::max(0, static_cast<int>((y_m - 0.5 - kGridYMin) * kGridInvCellSize));
        const int iy1 = std::min(RPC_GRID_NY, iy0 + 2);

        float xl_inst = nan_f;
        float xr_inst = nan_f;
        uint8_t l_solid = 0;
        uint8_t r_solid = 0;

        if (iy0 < iy1) {
            uint8_t row_bar[RPC_GRID_NX]{};
            uint8_t row_struct[RPC_GRID_NX]{};
            for (int iy = iy0; iy < iy1; ++iy) {
                const int row = iy * RPC_GRID_NX;
                for (int ix = 0; ix < RPC_GRID_NX; ++ix) {
                    const int idx = row + ix;
                    const uint8_t is_st = (wall_mask_[idx] != 0 || bldg_mask_[idx] != 0) ? 1 : 0;
                    const uint8_t is_outer = (is_st != 0 || foliage_curb_mask_[idx] != 0) ? 1 : 0;
                    if (is_st) row_struct[ix] = 1;
                    if (is_outer || (log_odds[idx] >= 2.8f && hits[idx] >= 3.0f)) {
                        row_bar[ix] = 1;
                    }
                }
            }

            const int ix_start_l = static_cast<int>(std::floor((xc - kHardInnerGateM - kGridXMin) * kGridInvCellSize));
            const int ix_start_r = static_cast<int>(std::ceil((xc + kHardInnerGateM - kGridXMin) * kGridInvCellSize));

            // Scan LEFT
            for (int ix = std::min(RPC_GRID_NX - 1, ix_start_l); ix >= 0; --ix) {
                if (row_bar[ix] != 0) {
                    const double x_hit = grid_cell_center_x(ix);
                    if (std::fabs(x_hit - xc) <= 18.0) {
                        xl_inst = static_cast<float>(x_hit);
                        l_solid = (row_struct[ix] != 0 || (ix > 0 && row_struct[ix - 1] != 0)) ? 1 : 0;
                    }
                    break;
                }
            }

            // Scan RIGHT
            for (int ix = std::max(0, ix_start_r); ix < RPC_GRID_NX; ++ix) {
                if (row_bar[ix] != 0) {
                    const double x_hit = grid_cell_center_x(ix);
                    if (std::fabs(x_hit - xc) <= 18.0) {
                        xr_inst = static_cast<float>(x_hit);
                        r_solid = (row_struct[ix] != 0 || (ix + 1 < RPC_GRID_NX && row_struct[ix + 1] != 0)) ? 1 : 0;
                    }
                    break;
                }
            }
        }

        // Asymmetric temporal smoothing
        if (is_finite_f(xl_inst)) {
            const float prev_l = x_left_smooth_[b];
            if (!is_finite_f(prev_l)) {
                x_left_smooth_[b] = xl_inst;
            } else {
                const double alpha_l = (xl_inst > prev_l) ? 0.55 : 0.25;
                x_left_smooth_[b] = static_cast<float>(alpha_l * xl_inst + (1.0 - alpha_l) * prev_l);
            }
            left_miss_cnt_[b] = 0;
        } else {
            ++left_miss_cnt_[b];
            if (left_miss_cnt_[b] >= 3) {
                x_left_smooth_[b] = nan_f;
                l_solid = 0;
            }
        }

        if (is_finite_f(xr_inst)) {
            const float prev_r = x_right_smooth_[b];
            if (!is_finite_f(prev_r)) {
                x_right_smooth_[b] = xr_inst;
            } else {
                const double alpha_r = (xr_inst < prev_r) ? 0.55 : 0.25;
                x_right_smooth_[b] = static_cast<float>(alpha_r * xr_inst + (1.0 - alpha_r) * prev_r);
            }
            right_miss_cnt_[b] = 0;
        } else {
            ++right_miss_cnt_[b];
            if (right_miss_cnt_[b] >= 3) {
                x_right_smooth_[b] = nan_f;
                r_solid = 0;
            }
        }

        corridor.x_left_wall_m[b] = x_left_smooth_[b];
        corridor.x_right_wall_m[b] = x_right_smooth_[b];
        corridor.left_solid_mask[b] = l_solid;
        corridor.right_solid_mask[b] = r_solid;
    }

    // 4. Build per-cell 2D BEV zone grid
    std::memset(corridor.zone_grid, RPC_ZONE_DRIVABLE_ROAD, RPC_GRID_CELLS);
    for (int b = 0; b < RPC_N_Y_BINS; ++b) {
        const int iy0 = std::max(0, static_cast<int>((static_cast<double>(corridor.y_bins_m[b]) - 0.5 - kGridYMin) * kGridInvCellSize));
        const int iy1 = std::min(RPC_GRID_NY, iy0 + 2);
        if (iy0 >= iy1) continue;

        const float xl = x_left_smooth_[b];
        const bool has_l = is_finite_f(xl) && (corridor.left_solid_mask[b] != 0);
        const float xr_w = x_right_smooth_[b];
        const bool has_r = is_finite_f(xr_w) && (corridor.right_solid_mask[b] != 0);

        if (!has_l && !has_r) continue;

        for (int ix = 0; ix < RPC_GRID_NX; ++ix) {
            const float x_cell = static_cast<float>(grid_cell_center_x(ix));
            uint8_t z = RPC_ZONE_DRIVABLE_ROAD;
            if (has_l) {
                if (x_cell >= xl - 1.2f && x_cell <= xl + 1.0f) {
                    z = RPC_ZONE_ROAD_BOUNDARY;
                } else if (x_cell < xl - 1.2f) {
                    z = RPC_ZONE_BEYOND_STRUCTURE;
                }
            }
            if (has_r) {
                if (x_cell >= xr_w - 1.0f && x_cell <= xr_w + 1.2f) {
                    z = RPC_ZONE_ROAD_BOUNDARY;
                } else if (x_cell > xr_w + 1.2f) {
                    z = RPC_ZONE_BEYOND_STRUCTURE;
                }
            }
            if (z != RPC_ZONE_DRIVABLE_ROAD) {
                for (int iy = iy0; iy < iy1; ++iy) {
                    corridor.zone_grid[iy * RPC_GRID_NX + ix] = z;
                }
            }
        }
    }

    // Any explicit WALL / BUILDING / FOLIAGE_CURB cell is at least ZONE_ROAD_BOUNDARY; remove from obstacle_cand_mask
    for (int i = 0; i < RPC_GRID_CELLS; ++i) {
        if (wall_mask_[i] != 0 || bldg_mask_[i] != 0 || foliage_curb_mask_[i] != 0) {
            if (corridor.zone_grid[i] == RPC_ZONE_DRIVABLE_ROAD) {
                corridor.zone_grid[i] = RPC_ZONE_ROAD_BOUNDARY;
            }
            obstacle_cand_mask[i] = 0;
        }
    }

    // Independent Left & Right EMA-smoothed corridor widths clamped to [2.2 m, 10.0 m]
    double valid_l[RPC_N_Y_BINS], valid_r[RPC_N_Y_BINS];
    int n_vl = 0, n_vr = 0;
    const int b_lim = std::min(45, RPC_N_Y_BINS);
    for (int b = 1; b < b_lim; ++b) {
        if (is_finite_f(x_left_smooth_[b])) {
            valid_l[n_vl++] = static_cast<double>(corridor.x_center_m[b] - x_left_smooth_[b]);
        }
        if (is_finite_f(x_right_smooth_[b])) {
            valid_r[n_vr++] = static_cast<double>(x_right_smooth_[b] - corridor.x_center_m[b]);
        }
    }
    if (n_vl >= 2) {
        std::nth_element(valid_l, valid_l + n_vl / 2, valid_l + n_vl);
        const double raw_lw = clamp_d(valid_l[n_vl / 2], 2.2, 10.0);
        left_width_ema_ = 0.20 * raw_lw + 0.80 * left_width_ema_;
    }
    if (n_vr >= 2) {
        std::nth_element(valid_r, valid_r + n_vr / 2, valid_r + n_vr);
        const double raw_rw = clamp_d(valid_r[n_vr / 2], 2.2, 10.0);
        right_width_ema_ = 0.20 * raw_rw + 0.80 * right_width_ema_;
    }
    for (int b = 0; b < RPC_N_Y_BINS; ++b) {
        if (is_finite_f(x_left_smooth_[b])) {
            corridor.x_left_wall_m[b] = corridor.x_center_m[b] - static_cast<float>(left_width_ema_);
        }
        if (is_finite_f(x_right_smooth_[b])) {
            corridor.x_right_wall_m[b] = corridor.x_center_m[b] + static_cast<float>(right_width_ema_);
        }
    }

    std::memcpy(last_zone_grid_, corridor.zone_grid, RPC_GRID_CELLS);
}

void SceneStructureAnalyzer::compute_drivable_freespace(
    RoadCorridorBuf& corridor,
    const RpcTrackOutput* tracks,
    int32_t num_tracks,
    const float* log_odds,
    const float* hits,
    const uint8_t* cell_class,
    int32_t num_points,
    const float* xr,
    const float* yr,
    const RpcEgoState& ego
) {
    constexpr double kEgoHalfW = 0.85;
    constexpr double kMinPassW = 1.70;
    constexpr double kMaxHorizonM = 55.0;

    // 1. Smooth baseline wall-bounded corridor edges relative to curved centerline x_c(y)
    double l_off_sum = 0.0, r_off_sum = 0.0;
    int l_off_cnt = 0, r_off_cnt = 0;
    for (int b = 1; b < std::min(48, RPC_N_Y_BINS); ++b) {
        if (is_finite_f(corridor.x_left_wall_m[b])) {
            l_off_sum += static_cast<double>(corridor.x_left_wall_m[b] - corridor.x_center_m[b]);
            ++l_off_cnt;
        }
        if (is_finite_f(corridor.x_right_wall_m[b])) {
            r_off_sum += static_cast<double>(corridor.x_right_wall_m[b] - corridor.x_center_m[b]);
            ++r_off_cnt;
        }
    }
    const double default_l_off = (l_off_cnt >= 2) ? clamp_d(l_off_sum / l_off_cnt, -9.5, -2.1) : -4.5;
    const double default_r_off = (r_off_cnt >= 2) ? clamp_d(r_off_sum / r_off_cnt, 2.1, 9.5) : 4.5;

    double xl_raw[RPC_N_Y_BINS], xr_raw[RPC_N_Y_BINS];
    for (int b = 0; b < RPC_N_Y_BINS; ++b) {
        const double xc = static_cast<double>(corridor.x_center_m[b]);
        const float xl_w = corridor.x_left_wall_m[b];
        const float xr_w = corridor.x_right_wall_m[b];
        xl_raw[b] = is_finite_f(xl_w) ? clamp_d(static_cast<double>(xl_w), xc - 9.5, xc - kEgoHalfW) : (xc + default_l_off);
        xr_raw[b] = is_finite_f(xr_w) ? clamp_d(static_cast<double>(xr_w), xc + kEgoHalfW, xc + 9.5) : (xc + default_r_off);
    }

    double xl_free[RPC_N_Y_BINS], xr_free[RPC_N_Y_BINS];
    for (int b = 0; b < RPC_N_Y_BINS; ++b) {
        const int i0 = std::max(0, b - 2);
        const int i1 = std::min(RPC_N_Y_BINS, b + 3);
        double sl = 0.0, sr = 0.0;
        for (int k = i0; k < i1; ++k) {
            sl += xl_raw[k];
            sr += xr_raw[k];
        }
        const double inv = 1.0 / static_cast<double>(i1 - i0);
        xl_free[b] = sl * inv;
        xr_free[b] = sr * inv;
    }

    // 2. Sensor perception visibility horizon on open road
    const double ego_spd = std::hypot(static_cast<double>(ego.vx_right_mps), static_cast<double>(ego.vy_fwd_mps));
    const double speed_horizon = clamp_d(22.0 + 2.6 * ego_spd, 22.0, kMaxHorizonM);
    double vis_reach = 22.0;
    if (num_points > 0 && xr != nullptr && yr != nullptr) {
        float fwd_y[RPC_MAX_POINTS];
        int32_t n_fwd = 0;
        const int32_t m = std::min(num_points, RPC_MAX_POINTS);
        for (int32_t i = 0; i < m; ++i) {
            if (yr[i] >= 2.0f && yr[i] <= static_cast<float>(kMaxHorizonM) && std::fabs(xr[i]) <= 12.0f) {
                fwd_y[n_fwd++] = yr[i];
            }
        }
        if (n_fwd > 0) {
            const double pos = 0.92 * static_cast<double>(n_fwd - 1);
            const int32_t idx_lo = static_cast<int32_t>(std::floor(pos));
            const int32_t idx_hi = std::min(n_fwd - 1, idx_lo + 1);
            const double frac = pos - static_cast<double>(idx_lo);
            std::nth_element(fwd_y, fwd_y + idx_lo, fwd_y + n_fwd);
            double v_p92 = static_cast<double>(fwd_y[idx_lo]);
            if (idx_hi > idx_lo) {
                const float* min_hi = std::min_element(fwd_y + idx_lo + 1, fwd_y + n_fwd);
                v_p92 += frac * (static_cast<double>(*min_hi) - v_p92);
            }
            vis_reach = std::max(vis_reach, v_p92 + 4.0);
        }
    }
    for (int b = RPC_N_Y_BINS - 1; b >= 2; --b) {
        if (is_finite_f(corridor.x_left_wall_m[b]) || is_finite_f(corridor.x_right_wall_m[b])) {
            vis_reach = std::max(vis_reach, static_cast<double>(corridor.y_bins_m[b]) + 3.0);
            break;
        }
    }
    const double open_horizon_m = clamp_d(std::min(std::max(speed_horizon, vis_reach), kMaxHorizonM), 18.0, kMaxHorizonM);

    double y_stop = open_horizon_m;
    int32_t blocked_by = RPC_BLOCKED_OPEN;

    // 3. Direct Occupancy-Grid Close Side-Wall Narrowing + Frontal Blocker Scan
    const int b_scan_lim = std::min(RPC_N_Y_BINS, static_cast<int>(std::ceil(y_stop)));
    for (int b = 1; b < b_scan_lim; ++b) {
        const double y_m = static_cast<double>(corridor.y_bins_m[b]);
        if (y_m >= y_stop) break;
        const double xc = static_cast<double>(corridor.x_center_m[b]);
        const int iy0 = std::max(0, static_cast<int>((y_m - 0.5 - kGridYMin) * kGridInvCellSize));
        const int iy1 = std::min(RPC_GRID_NY, iy0 + 2);
        if (iy0 >= iy1) continue;

        auto is_side_wall = [&](int idx) -> bool {
            return log_odds[idx] >= 2.6f && hits[idx] >= 2.5f &&
                   (cell_class[idx] == RPC_CLUTTER_GUARDRAIL || cell_class[idx] == RPC_CLUTTER_BUILDING);
        };
        auto is_solid_occ = [&](int idx) -> bool {
            return log_odds[idx] >= 2.6f && hits[idx] >= 2.5f &&
                   (cell_class[idx] == RPC_CLUTTER_OBJECT ||
                    cell_class[idx] == RPC_CLUTTER_GUARDRAIL ||
                    cell_class[idx] == RPC_CLUTTER_BUILDING);
        };

        // 3A. Narrow-first close side walls in [0.85 .. 2.2 m]
        const int ix_l0 = std::max(0, static_cast<int>(std::floor((xc - 2.2 - kGridXMin) * kGridInvCellSize)));
        const int ix_l1 = std::min(RPC_GRID_NX - 1, static_cast<int>(std::ceil((xc - kEgoHalfW - kGridXMin) * kGridInvCellSize)) - 1);
        for (int ix = ix_l1; ix >= ix_l0; --ix) {
            bool hit = false;
            for (int iy = iy0; iy < iy1; ++iy) {
                if (is_side_wall(iy * RPC_GRID_NX + ix)) { hit = true; break; }
            }
            if (hit) {
                const double x_inner_l = grid_cell_center_x(ix) + 0.25;
                xl_free[b] = std::max(xl_free[b], std::min(xc - kEgoHalfW, x_inner_l));
                break;
            }
        }

        const int ix_r0 = std::max(0, static_cast<int>(std::floor((xc + kEgoHalfW - kGridXMin) * kGridInvCellSize)));
        const int ix_r1 = std::min(RPC_GRID_NX - 1, static_cast<int>(std::ceil((xc + 2.2 - kGridXMin) * kGridInvCellSize)) - 1);
        for (int ix = ix_r0; ix <= ix_r1; ++ix) {
            bool hit = false;
            for (int iy = iy0; iy < iy1; ++iy) {
                if (is_side_wall(iy * RPC_GRID_NX + ix)) { hit = true; break; }
            }
            if (hit) {
                const double x_inner_r = grid_cell_center_x(ix) - 0.25;
                xr_free[b] = std::min(xr_free[b], std::max(xc + kEgoHalfW, x_inner_r));
                break;
            }
        }

        // 3B. Frontal blocker scan strictly inside +-0.85 m center-path tube
        const int ix0 = std::max(0, static_cast<int>(std::floor((xc - kEgoHalfW - kGridXMin) * kGridInvCellSize)));
        const int ix1 = std::min(RPC_GRID_NX - 1, static_cast<int>(std::ceil((xc + kEgoHalfW - kGridXMin) * kGridInvCellSize)) - 1);
        if (ix0 <= ix1) {
            int solid_cnt = 0;
            bool has_road_obj = false;
            bool has_struct = false;
            int cols_hit = 0;
            double min_xh = 1e9, max_xh = -1e9;
            for (int ix = ix0; ix <= ix1; ++ix) {
                bool col_occ = false;
                for (int iy = iy0; iy < iy1; ++iy) {
                    const int idx = iy * RPC_GRID_NX + ix;
                    if (is_solid_occ(idx)) {
                        ++solid_cnt;
                        col_occ = true;
                        const uint8_t cls = cell_class[idx];
                        if (cls == RPC_CLUTTER_OBJECT) has_road_obj = true;
                        if (cls == RPC_CLUTTER_GUARDRAIL || cls == RPC_CLUTTER_BUILDING) has_struct = true;
                    }
                }
                if (col_occ) {
                    ++cols_hit;
                    const double xh = grid_cell_center_x(ix);
                    if (xh < min_xh) min_xh = xh;
                    if (xh > max_xh) max_xh = xh;
                }
            }
            if (solid_cnt >= 2) {
                const bool crosses_center = (cols_hit >= 3) || (cols_hit >= 2 && min_xh <= xc + 0.15 && max_xh >= xc - 0.15);
                if (has_road_obj || crosses_center) {
                    const double y_cand = std::max(2.0, y_m - 1.0);
                    if (y_cand < y_stop) {
                        y_stop = y_cand;
                        blocked_by = (has_struct && !has_road_obj) ? RPC_BLOCKED_WALL : RPC_BLOCKED_STATIC;
                    }
                    break;
                }
            }
        }
    }

    // 4. Confirmed Dynamic & Static Track Path Truncation + Lateral Shoulder Carving
    if (tracks != nullptr && num_tracks > 0) {
        for (int32_t i = 0; i < num_tracks; ++i) {
            const RpcTrackOutput& t = tracks[i];
            if (t.state != RPC_TRACK_STATE_CONFIRMED && t.state != RPC_TRACK_STATE_COASTED) continue;
            if (t.y < 1.5f || t.y > static_cast<float>(kMaxHorizonM)) continue;

            const double hdg = static_cast<double>(t.orientation_deg) * kDegToRad;
            const double ch = std::fabs(std::cos(hdg));
            const double sh = std::fabs(std::sin(hdg));
            const double half_len_y = 0.5 * (static_cast<double>(t.major_size) * ch + static_cast<double>(t.minor_size) * sh);
            const double half_wid_x = 0.5 * (static_cast<double>(t.major_size) * sh + static_cast<double>(t.minor_size) * ch);

            const double y_near = std::max(2.0, static_cast<double>(t.y) - half_len_y - 0.7);
            const double y_far = std::min(static_cast<double>(RPC_N_Y_BINS), static_cast<double>(t.y) + half_len_y + 0.5);
            const double obs_x_l = static_cast<double>(t.x) - half_wid_x - 0.35;
            const double obs_x_r = static_cast<double>(t.x) + half_wid_x + 0.35;

            const int b_ref = clamp_i(rint_to_int(static_cast<double>(t.y)) - 1, 0, RPC_N_Y_BINS - 1);
            const double xc_t = static_cast<double>(corridor.x_center_m[b_ref]);

            if (obs_x_l <= xc_t + kEgoHalfW && obs_x_r >= xc_t - kEgoHalfW) {
                if (y_near < y_stop) {
                    y_stop = y_near;
                    blocked_by = (t.is_stationary == 0) ? RPC_BLOCKED_DYNAMIC : RPC_BLOCKED_STATIC;
                }
            } else {
                const int b0 = std::max(0, static_cast<int>(std::floor(y_near - 2.0)) - 1);
                const int b1 = std::min(RPC_N_Y_BINS, static_cast<int>(std::ceil(y_far + 1.5)));
                for (int b = b0; b < b1; ++b) {
                    const double yb = static_cast<double>(corridor.y_bins_m[b]);
                    double w_tap = 1.0;
                    if (yb < y_near) w_tap = std::max(0.0, 1.0 - (y_near - yb) / 2.0);
                    else if (yb > y_far) w_tap = std::max(0.0, 1.0 - (yb - y_far) / 1.5);
                    if (w_tap <= 0.0) continue;

                    if (obs_x_r < xc_t) {
                        const double target_l = std::max(xl_free[b], obs_x_r);
                        xl_free[b] += w_tap * (target_l - xl_free[b]);
                    } else if (obs_x_l > xc_t) {
                        const double target_r = std::min(xr_free[b], obs_x_l);
                        xr_free[b] += w_tap * (target_r - xr_free[b]);
                    }
                }
            }
        }
    }

    // 5. Pinch-Point / Squeeze Check
    const int b_sq_lim = std::min(RPC_N_Y_BINS, static_cast<int>(std::ceil(y_stop)));
    for (int b = 1; b < b_sq_lim; ++b) {
        const double y_m = static_cast<double>(corridor.y_bins_m[b]);
        if (y_m >= y_stop) break;
        if ((xr_free[b] - xl_free[b]) < kMinPassW) {
            const double y_cand = std::max(2.0, y_m - 0.8);
            if (y_cand < y_stop) {
                y_stop = y_cand;
                blocked_by = RPC_BLOCKED_SQUEEZE;
            }
            break;
        }
    }

    // 6. Asymmetric Temporal Smoothing
    const double target_len = clamp_d(y_stop, 2.0, kMaxHorizonM);
    const double alpha_len = (target_len < drivable_len_smooth_) ? 0.65 : 0.18;
    drivable_len_smooth_ = alpha_len * target_len + (1.0 - alpha_len) * drivable_len_smooth_;

    for (int b = 0; b < RPC_N_Y_BINS; ++b) {
        corridor.x_left_free_m[b] = static_cast<float>(xl_free[b]);
        corridor.x_right_free_m[b] = static_cast<float>(xr_free[b]);
    }
    corridor.drivable_length_m = static_cast<float>(drivable_len_smooth_);
    corridor.blocked_by = blocked_by;
}

}  // namespace rpc
