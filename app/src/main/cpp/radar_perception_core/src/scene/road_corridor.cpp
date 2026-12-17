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

}  // namespace rpc
