#include "structure_classifier.hpp"
#include "../grid/grid_constants.hpp"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

namespace rpc {

void StructureClassifier::reset() {
    num_prev_structs_ = 0;
    next_wall_id_ = 1;
    next_bldg_id_ = 1;
    next_foliage_id_ = 1;
}

void StructureClassifier::classify(
    const uint8_t* obstacle_cand_mask,
    const float* log_odds,
    const float* hits,
    const float* snr_mean,
    const float* snr_var,
    const uint8_t* foliage_mask,
    const RpcEgoState& ego,
    double kappa_ema,
    CclWorkspace& ccl_ws,
    uint8_t* cell_class,
    uint8_t* out_wall_mask,
    uint8_t* out_bldg_mask,
    uint8_t* out_foliage_curb_mask,
    RpcSceneStructure* out_structs,
    int32_t& out_num_structs,
    double* out_left_walls,
    int32_t& out_num_left_walls,
    double* out_right_walls,
    int32_t& out_num_right_walls
) {
    std::memset(out_wall_mask, 0, RPC_GRID_CELLS);
    std::memset(out_bldg_mask, 0, RPC_GRID_CELLS);
    std::memset(out_foliage_curb_mask, 0, RPC_GRID_CELLS);
    out_num_structs = 0;
    out_num_left_walls = 0;
    out_num_right_walls = 0;

    auto center_at_y = [kappa_ema](double y_m) {
        return corridor_center_x(kappa_ema, y_m);
    };

    auto behind_free_frac = [log_odds](double cx_m, double cy_m) -> double {
        const double r_c = std::hypot(cx_m, cy_m);
        if (r_c < 1.0) return 1.0;
        const double ux = cx_m / r_c;
        const double uy = cy_m / r_c;
        int free_cnt = 0;
        int tot_cnt = 0;
        const double drs[5] = {1.5, 2.0, 2.5, 3.0, 3.5};
        for (int k = 0; k < 5; ++k) {
            const double bx = cx_m + ux * drs[k];
            const double by = cy_m + uy * drs[k];
            const int bix = static_cast<int>(std::floor((bx - kGridXMin) * kGridInvCellSize));
            const int biy = static_cast<int>(std::floor((by - kGridYMin) * kGridInvCellSize));
            if (grid_in_bounds(biy, bix)) {
                ++tot_cnt;
                if (log_odds[biy * RPC_GRID_NX + bix] < -0.15f) ++free_cnt;
            }
        }
        return (tot_cnt > 0) ? (static_cast<double>(free_cnt) / static_cast<double>(tot_cnt)) : 0.0;
    };

    // Step 2A: Classify candidate isotropic CCL components into disjoint bldg_mask / wall_mask
    extract_ccl_grid(obstacle_cand_mask, 2, 2, ccl_ws);
    for (int32_t c = 0; c < ccl_ws.num_components; ++c) {
        const int32_t sz = ccl_ws.comp_size[c];
        if (sz < 4) continue;
        const int32_t* cells = ccl_ws.cells + ccl_ws.comp_offset[c];
        const PcaStats pca = compute_component_pca(cells, sz, kappa_ema);
        if (pca.min_d_center_m <= kHardInnerGateM) continue;

        // Crossing-pedestrian wake guard (Scenario 7: W9404): block transverse decaying wakes near road center
        const double road_ang = std::atan2(1.0, -kappa_ema * pca.cy_m);
        const double raw_d_ang = std::fmod(std::fabs((pca.angle_rad - road_ang) * kRadToDeg), 180.0);
        const double delta_road_ang_deg = std::min(raw_d_ang, 180.0 - raw_d_ang);
        double hit_sum = 0.0;
        for (int32_t k = 0; k < sz; ++k) hit_sum += static_cast<double>(hits[cells[k]]);
        const double comp_hits = hit_sum / static_cast<double>(sz);
        if (std::fabs(pca.cx_m) <= 4.0 && delta_road_ang_deg >= 55.0 && comp_hits < 3.0) {
            continue;
        }

        const bool is_building = (pca.min_d_center_m >= 2.5) &&
                                 ((pca.l_min_m >= 2.4 && pca.area_m2 >= 8.5) ||
                                  (pca.l_maj_m >= 4.5 && pca.l_min_m >= 2.6));
        const bool is_wall = (!is_building) && (pca.min_d_center_m >= 2.3) &&
                             ((pca.l_maj_m >= 5.5 && pca.eig_ratio >= 4.5) ||
                              (pca.l_maj_m >= 7.5 && pca.l_min_m <= 2.5));

        if (is_building) {
            for (int32_t k = 0; k < sz; ++k) out_bldg_mask[cells[k]] = 1;
        } else if (is_wall) {
            for (int32_t k = 0; k < sz; ++k) out_wall_mask[cells[k]] = 1;
        }
    }

    // Step 2B: Longitudinal column-band wall mask (excludes bldg_mask)
    int32_t col_counts[RPC_GRID_NX]{};
    for (int iy = 0; iy < RPC_GRID_NY; ++iy) {
        const int row = iy * RPC_GRID_NX;
        for (int ix = 0; ix < RPC_GRID_NX; ++ix) {
            const uint8_t v = (obstacle_cand_mask[row + ix] != 0 && out_bldg_mask[row + ix] == 0) ? 1 : 0;
            non_bldg_cand_[row + ix] = v;
            col_counts[ix] += v;
        }
    }

    int32_t ys_hit[RPC_GRID_NY];
    for (int ix = 1; ix < RPC_GRID_NX - 1; ++ix) {
        const double cx_band = grid_cell_center_x(ix);
        if (std::fabs(cx_band) < kHardInnerGateM || std::fabs(cx_band) > 16.0) continue;
        if (col_counts[ix - 1] + col_counts[ix] + col_counts[ix + 1] < 4) continue;

        int32_t n_hits = 0;
        for (int iy = 0; iy < RPC_GRID_NY; ++iy) {
            const int row = iy * RPC_GRID_NX;
            if (non_bldg_cand_[row + ix - 1] || non_bldg_cand_[row + ix] || non_bldg_cand_[row + ix + 1]) {
                ys_hit[n_hits++] = iy;
            }
        }
        if (n_hits >= 4) {
            const double span_y_band = static_cast<double>(ys_hit[n_hits - 1] - ys_hit[0]) * kGridCellSize;
            if (span_y_band >= 6.5) {
                for (int32_t h = 0; h < n_hits; ++h) {
                    const int iy_h = ys_hit[h];
                    const double y_m = grid_cell_center_y(iy_h);
                    const double xc_y = center_at_y(y_m);
                    const int row = iy_h * RPC_GRID_NX;
                    for (int dx_col = -1; dx_col <= 1; ++dx_col) {
                        const int c_ix = ix + dx_col;
                        if (non_bldg_cand_[row + c_ix]) {
                            const double x_m = grid_cell_center_x(c_ix);
                            if (std::fabs(x_m - xc_y) > kHardInnerGateM) {
                                out_wall_mask[row + c_ix] = 1;
                            }
                        }
                    }
                }
            }
        }
    }

    // Step 2B-2: Building Corner Absorption (Scenario 2: S11405)
    bool any_wb = false;
    for (int i = 0; i < RPC_GRID_CELLS; ++i) {
        const bool is_wb = (out_wall_mask[i] != 0 || out_bldg_mask[i] != 0);
        if (is_wb) any_wb = true;
        rem_outer_[i] = (obstacle_cand_mask[i] != 0 && !is_wb) ? 1 : 0;
    }
    if (any_wb) {
        const int r_cells = std::max(1, static_cast<int>(std::lround(3.5 * kGridInvCellSize)));
        extract_ccl_grid(rem_outer_, 2, 2, ccl_ws);
        for (int32_t c = 0; c < ccl_ws.num_components; ++c) {
            const int32_t sz = ccl_ws.comp_size[c];
            if (sz < 2) continue;
            const int32_t* cells = ccl_ws.cells + ccl_ws.comp_offset[c];
            const PcaStats pca = compute_component_pca(cells, sz, kappa_ema);
            if (pca.min_d_center_m < 3.8) continue;
            double h_sum = 0.0;
            for (int32_t k = 0; k < sz; ++k) h_sum += static_cast<double>(hits[cells[k]]);
            if (h_sum / static_cast<double>(sz) < 2.4) continue;

            const int c_iy = clamp_i(static_cast<int>(std::floor((pca.cy_m - kGridYMin) * kGridInvCellSize)), 0, RPC_GRID_NY - 1);
            const int c_ix = clamp_i(static_cast<int>(std::floor((pca.cx_m - kGridXMin) * kGridInvCellSize)), 0, RPC_GRID_NX - 1);
            const int y0_c = std::max(0, c_iy - r_cells);
            const int y1_c = std::min(RPC_GRID_NY - 1, c_iy + r_cells);
            const int x0_c = std::max(0, c_ix - r_cells);
            const int x1_c = std::min(RPC_GRID_NX - 1, c_ix + r_cells);
            bool near_wb = false;
            for (int ny = y0_c; ny <= y1_c && !near_wb; ++ny) {
                const int nrow = ny * RPC_GRID_NX;
                for (int nx = x0_c; nx <= x1_c; ++nx) {
                    if (out_wall_mask[nrow + nx] != 0 || out_bldg_mask[nrow + nx] != 0) {
                        near_wb = true;
                        break;
                    }
                }
            }
            if (near_wb && behind_free_frac(pca.cx_m, pca.cy_m) <= 0.25) {
                for (int32_t k = 0; k < sz; ++k) out_bldg_mask[cells[k]] = 1;
            }
        }
    }

    // Step 2C: Range-Adaptive Deterministic POLE_EXEMPT Rescue (Plan #132C Part 1 & 2)
    int32_t base_pole_count = 0;
    for (int iy = 0; iy < RPC_GRID_NY; ++iy) {
        const bool is_mid = (grid_cell_center_y(iy) >= 12.0);
        const int row = iy * RPC_GRID_NX;
        for (int ix = 0; ix < RPC_GRID_NX; ++ix) {
            const int i = row + ix;
            const bool var_ok = (snr_var == nullptr || snr_var[i] < 45.0f);
            const bool near_cand = (!is_mid) && (out_wall_mask[i] != 0) && (out_bldg_mask[i] == 0) &&
                                   (snr_mean[i] >= 6.8f) && (log_odds[i] >= 5.2f) && var_ok;
            const bool mid_cand = is_mid && (out_wall_mask[i] != 0 || obstacle_cand_mask[i] != 0) &&
                                  (out_bldg_mask[i] == 0) && (snr_mean[i] >= 7.5f) && (log_odds[i] >= 3.8f) && var_ok;
            const bool cand = near_cand || mid_cand;
            base_pole_cand_[i] = cand ? 1 : 0;
            if (cand) ++base_pole_count;
        }
    }

    std::memset(bright_pole_exempt_, 0, sizeof(bright_pole_exempt_));
    if (base_pole_count > 0) {
        for (int iy = 0; iy < RPC_GRID_NY; ++iy) {
            const bool is_mid = (grid_cell_center_y(iy) >= 12.0);
            const int row = iy * RPC_GRID_NX;
            for (int ix = 0; ix < RPC_GRID_NX; ++ix) {
                if (base_pole_cand_[row + ix] == 0) continue;

                // 1) Compactness in Y (+-3 cells = +-1.5m) and X (+-2 cells = +-1.0m)
                int y_cnt = 0;
                const int y0_c = std::max(0, iy - 3);
                const int y1_c = std::min(RPC_GRID_NY - 1, iy + 3);
                for (int ny = y0_c; ny <= y1_c; ++ny) {
                    y_cnt += base_pole_cand_[ny * RPC_GRID_NX + ix];
                }
                if (y_cnt > 2) continue;

                int x_cnt = 0;
                const int x0_c = std::max(0, ix - 2);
                const int x1_c = std::min(RPC_GRID_NX - 1, ix + 2);
                for (int nx = x0_c; nx <= x1_c; ++nx) {
                    x_cnt += base_pole_cand_[row + nx];
                }
                if (x_cnt > 2) continue;

                // 2) Attached non-wall road body veto in +-1.5m Y, +-0.5m X
                const int y0_b = std::max(0, iy - 3);
                const int y1_b = std::min(RPC_GRID_NY - 1, iy + 3);
                const int x0_w = std::max(0, ix - 1);
                const int x1_w = std::min(RPC_GRID_NX - 1, ix + 1);
                int non_wall_cnt = 0;
                for (int ny = y0_b; ny <= y1_b; ++ny) {
                    const int nrow = ny * RPC_GRID_NX;
                    for (int nx = x0_w; nx <= x1_w; ++nx) {
                        const int idx = nrow + nx;
                        if (obstacle_cand_mask[idx] != 0 && out_wall_mask[idx] == 0 && out_bldg_mask[idx] == 0) {
                            ++non_wall_cnt;
                        }
                    }
                }
                if (non_wall_cnt >= 3) continue;

                // 3) Local wall contrast: peak SNR >= mean(neighbor non-pole wall) + 2.8 dB
                const int y0_w = std::max(0, iy - 5);
                const int y1_w = std::min(RPC_GRID_NY - 1, iy + 5);
                double nbr_sum = 0.0;
                int nbr_cnt = 0;
                for (int ny = y0_w; ny <= y1_w; ++ny) {
                    const int nrow = ny * RPC_GRID_NX;
                    for (int nx = x0_w; nx <= x1_w; ++nx) {
                        const int idx = nrow + nx;
                        if (out_wall_mask[idx] != 0 && base_pole_cand_[idx] == 0) {
                            nbr_sum += static_cast<double>(snr_mean[idx]);
                            ++nbr_cnt;
                        }
                    }
                }
                if (nbr_cnt > 0) {
                    const double nbr_snr = nbr_sum / static_cast<double>(nbr_cnt);
                    if (static_cast<double>(snr_mean[row + ix]) - nbr_snr < 2.8) continue;
                } else if (out_wall_mask[row + ix] != 0 || !is_mid) {
                    continue;
                }

                bright_pole_exempt_[row + ix] = 1;
            }
        }
    }

    // Remove building & pole cells from wall_mask
    for (int i = 0; i < RPC_GRID_CELLS; ++i) {
        if (out_bldg_mask[i] != 0 || bright_pole_exempt_[i] != 0) {
            out_wall_mask[i] = 0;
        }
    }

    // Step 2C-2: Dedicated FOLIAGE_CURB Pass (Scenarios 1, 4, 5, 8 — un-blindfolds sparse trees!)
    bool any_fol_cand = false;
    for (int iy = 0; iy < RPC_GRID_NY; ++iy) {
        const double ym = grid_cell_center_y(iy);
        const double xc_y = center_at_y(ym);
        const int row = iy * RPC_GRID_NX;
        for (int ix = 0; ix < RPC_GRID_NX; ++ix) {
            const int i = row + ix;
            if (out_bldg_mask[i] != 0 || out_wall_mask[i] != 0 || bright_pole_exempt_[i] != 0) {
                foliage_cand_[i] = 0;
                continue;
            }
            const double xm = grid_cell_center_x(ix);
            if (std::fabs(xm - xc_y) <= 2.3) {
                foliage_cand_[i] = 0;
                continue;
            }
            const bool soft_fol = (log_odds[i] >= 1.2f) && (hits[i] >= 1.2f) &&
                                  (hits[i] <= 3.1f) && (snr_mean[i] <= 4.5f);
            const bool is_fol = soft_fol ||
                                (cell_class[i] == RPC_CLUTTER_FOLIAGE) ||
                                (foliage_mask != nullptr && foliage_mask[i] != 0);
            foliage_cand_[i] = is_fol ? 1 : 0;
            if (is_fol) any_fol_cand = true;
        }
    }
    if (any_fol_cand) {
        extract_ccl_grid(foliage_cand_, 4, 3, ccl_ws);
        for (int32_t c = 0; c < ccl_ws.num_components; ++c) {
            const int32_t sz = ccl_ws.comp_size[c];
            if (sz < 3) continue;
            const int32_t* cells = ccl_ws.cells + ccl_ws.comp_offset[c];
            int y0_f = RPC_GRID_NY, y1_f = 0;
            for (int32_t k = 0; k < sz; ++k) {
                const int iy = cells[k] / RPC_GRID_NX;
                if (iy < y0_f) y0_f = iy;
                if (iy > y1_f) y1_f = iy;
            }
            const double span_y = static_cast<double>(y1_f - y0_f + 1) * kGridCellSize;
            if (span_y >= 2.5 || sz >= 6) {
                for (int32_t k = 0; k < sz; ++k) out_foliage_curb_mask[cells[k]] = 1;
            }
        }
    }

    // Strict single-owner mutual exclusion
    for (int i = 0; i < RPC_GRID_CELLS; ++i) {
        road_obj_mask_[i] = (obstacle_cand_mask[i] != 0 &&
                             out_bldg_mask[i] == 0 &&
                             out_wall_mask[i] == 0 &&
                             bright_pole_exempt_[i] == 0 &&
                             out_foliage_curb_mask[i] == 0)
                                ? 1
                                : 0;
    }

    // Step 2D: Ego-warp previous WALL/BUILDING centroids for persistent ID association
    PrevStructSlot warped_prev[RPC_MAX_STRUCTURES];
    uint8_t used_prev[RPC_MAX_STRUCTURES]{};
    const double c_w = std::cos(static_cast<double>(ego.delta_yaw_rad));
    const double s_w = std::sin(static_cast<double>(ego.delta_yaw_rad));
    for (int32_t i = 0; i < num_prev_structs_; ++i) {
        warped_prev[i] = prev_structs_[i];
        if (ego.is_standstill == 0) {
            warp_xy_forward(
                prev_structs_[i].cx_m, prev_structs_[i].cy_m,
                static_cast<double>(ego.delta_x_m), static_cast<double>(ego.delta_y_m),
                c_w, s_w,
                warped_prev[i].cx_m, warped_prev[i].cy_m
            );
        }
    }

    PrevStructSlot next_prev[RPC_MAX_STRUCTURES];
    int32_t num_next_prev = 0;

    auto assign_sid = [&](int32_t lbl, double cx_m, double cy_m) -> int32_t {
        int32_t best_idx = -1;
        double best_d = 4.5;
        for (int32_t i = 0; i < num_prev_structs_; ++i) {
            if (warped_prev[i].label != lbl || used_prev[i] != 0) continue;
            const double d = std::hypot(cx_m - warped_prev[i].cx_m, cy_m - warped_prev[i].cy_m);
            if (d < best_d) {
                best_d = d;
                best_idx = i;
            }
        }
        int32_t sid_num = 0;
        if (best_idx >= 0) {
            used_prev[best_idx] = 1;
            sid_num = warped_prev[best_idx].sid_num;
        } else if (lbl == RPC_STRUCT_BUILDING) {
            sid_num = next_bldg_id_++;
        } else if (lbl == RPC_STRUCT_FOLIAGE_CURB) {
            sid_num = next_foliage_id_++;
        } else {
            sid_num = next_wall_id_++;
        }
        if (num_next_prev < RPC_MAX_STRUCTURES) {
            next_prev[num_next_prev++] = {lbl, sid_num, cx_m, cy_m};
        }
        return sid_num;
    };

    auto push_struct = [&](const RpcSceneStructure& s) {
        if (out_num_structs < RPC_MAX_STRUCTURES) {
            out_structs[out_num_structs++] = s;
        }
    };

    // 1) Buildings
    extract_ccl_grid(out_bldg_mask, 2, 2, ccl_ws);
    for (int32_t c = 0; c < ccl_ws.num_components; ++c) {
        const int32_t sz = ccl_ws.comp_size[c];
        if (sz < 4) continue;
        const PcaStats pca = compute_component_pca(ccl_ws.cells + ccl_ws.comp_offset[c], sz, kappa_ema);
        const int32_t sid = assign_sid(RPC_STRUCT_BUILDING, pca.cx_m, pca.cy_m);
        RpcSceneStructure det{};
        det.label = RPC_STRUCT_BUILDING;
        det.sid_num = sid;
        det.cx_m = static_cast<float>(pca.cx_m);
        det.cy_m = static_cast<float>(pca.cy_m);
        det.l_maj_m = static_cast<float>(pca.l_maj_m);
        det.l_min_m = static_cast<float>(pca.l_min_m);
        det.angle_rad = static_cast<float>(pca.angle_rad);
        det.area_m2 = static_cast<float>(pca.area_m2);
        det.eig_ratio = static_cast<float>(pca.eig_ratio);
        det.min_d_center_m = static_cast<float>(pca.min_d_center_m);
        push_struct(det);

        if (pca.mean_d_lat_signed_m < 0.0) {
            if (out_num_left_walls < RPC_MAX_STRUCTURES) out_left_walls[out_num_left_walls++] = pca.cx_m;
        } else {
            if (out_num_right_walls < RPC_MAX_STRUCTURES) out_right_walls[out_num_right_walls++] = pca.cx_m;
        }
    }

    // 2) Walls (dy_rad=4, dx_rad=2 + parallel-wall fragment merge)
    extract_ccl_grid(out_wall_mask, 4, 2, ccl_ws);
    // Assign each valid wall component to a merged group index
    int32_t comp_group[kMaxCclComponents];
    int32_t num_groups = 0;
    for (int32_t c = 0; c < ccl_ws.num_components; ++c) {
        comp_group[c] = -1;
        const int32_t sz = ccl_ws.comp_size[c];
        if (sz < 3) continue;
        const int32_t* cells = ccl_ws.cells + ccl_ws.comp_offset[c];
        int32_t y0_c = RPC_GRID_NY, y1_c = -1;
        double xsum_c = 0.0;
        for (int32_t k = 0; k < sz; ++k) {
            const int iy = cells[k] / RPC_GRID_NX;
            const int ix = cells[k] - iy * RPC_GRID_NX;
            if (iy < y0_c) y0_c = iy;
            if (iy > y1_c) y1_c = iy;
            xsum_c += static_cast<double>(ix);
        }
        const double xm_c = xsum_c / static_cast<double>(sz);

        int32_t target_g = -1;
        for (int32_t g = 0; g < num_groups; ++g) {
            const double mxm = merged_xsum_[g] / static_cast<double>(merged_size_[g]);
            if (std::fabs(xm_c - mxm) <= 3.0 &&
                y0_c <= merged_y1_[g] + 5 &&
                y1_c >= merged_y0_[g] - 5) {
                target_g = g;
                break;
            }
        }
        if (target_g >= 0) {
            comp_group[c] = target_g;
            merged_size_[target_g] += sz;
            if (y0_c < merged_y0_[target_g]) merged_y0_[target_g] = y0_c;
            if (y1_c > merged_y1_[target_g]) merged_y1_[target_g] = y1_c;
            merged_xsum_[target_g] += xsum_c;
        } else if (num_groups < kMaxCclComponents) {
            target_g = num_groups++;
            comp_group[c] = target_g;
            merged_size_[target_g] = sz;
            merged_y0_[target_g] = y0_c;
            merged_y1_[target_g] = y1_c;
            merged_xsum_[target_g] = xsum_c;
        }
    }

    // Pack merged group cell lists contiguously into merged_cells_
    int32_t cursor = 0;
    for (int32_t g = 0; g < num_groups; ++g) {
        merged_offset_[g] = cursor;
        int32_t written = 0;
        for (int32_t c = 0; c < ccl_ws.num_components; ++c) {
            if (comp_group[c] != g) continue;
            const int32_t sz = ccl_ws.comp_size[c];
            std::memcpy(merged_cells_ + cursor + written,
                        ccl_ws.cells + ccl_ws.comp_offset[c],
                        static_cast<size_t>(sz) * sizeof(int32_t));
            written += sz;
        }
        const PcaStats pca = compute_component_pca(merged_cells_ + cursor, written, kappa_ema);
        cursor += written;

        const int32_t sid = assign_sid(RPC_STRUCT_WALL, pca.cx_m, pca.cy_m);
        RpcSceneStructure det{};
        det.label = RPC_STRUCT_WALL;
        det.sid_num = sid;
        det.cx_m = static_cast<float>(pca.cx_m);
        det.cy_m = static_cast<float>(pca.cy_m);
        det.l_maj_m = static_cast<float>(pca.l_maj_m);
        det.l_min_m = static_cast<float>(pca.l_min_m);
        det.angle_rad = static_cast<float>(pca.angle_rad);
        det.area_m2 = static_cast<float>(pca.area_m2);
        det.eig_ratio = static_cast<float>(pca.eig_ratio);
        det.min_d_center_m = static_cast<float>(pca.min_d_center_m);
        push_struct(det);

        if (pca.mean_d_lat_signed_m < 0.0) {
            if (out_num_left_walls < RPC_MAX_STRUCTURES) out_left_walls[out_num_left_walls++] = pca.cx_m;
        } else {
            if (out_num_right_walls < RPC_MAX_STRUCTURES) out_right_walls[out_num_right_walls++] = pca.cx_m;
        }
    }

    // 2B) Foliage Curbs (FOLIAGE_CURB -> persistent F1, F2, ...)
    extract_ccl_grid(out_foliage_curb_mask, 4, 3, ccl_ws);
    for (int32_t c = 0; c < ccl_ws.num_components; ++c) {
        const int32_t sz = ccl_ws.comp_size[c];
        if (sz < 3) continue;
        const PcaStats pca = compute_component_pca(ccl_ws.cells + ccl_ws.comp_offset[c], sz, kappa_ema);
        const int32_t sid = assign_sid(RPC_STRUCT_FOLIAGE_CURB, pca.cx_m, pca.cy_m);
        RpcSceneStructure det{};
        det.label = RPC_STRUCT_FOLIAGE_CURB;
        det.sid_num = sid;
        det.cx_m = static_cast<float>(pca.cx_m);
        det.cy_m = static_cast<float>(pca.cy_m);
        det.l_maj_m = static_cast<float>(pca.l_maj_m);
        det.l_min_m = static_cast<float>(pca.l_min_m);
        det.angle_rad = static_cast<float>(pca.angle_rad);
        det.area_m2 = static_cast<float>(pca.area_m2);
        det.eig_ratio = static_cast<float>(pca.eig_ratio);
        det.min_d_center_m = static_cast<float>(pca.min_d_center_m);
        push_struct(det);
    }

    // Save next persistent structure list
    num_prev_structs_ = num_next_prev;
    for (int32_t i = 0; i < num_next_prev; ++i) {
        prev_structs_[i] = next_prev[i];
    }

    // 3) Isolated Bright Metallic Poles (POLE_EXEMPT)
    extract_ccl_grid(bright_pole_exempt_, 1, 1, ccl_ws);
    for (int32_t c = 0; c < ccl_ws.num_components; ++c) {
        const int32_t sz = ccl_ws.comp_size[c];
        const int32_t* cells = ccl_ws.cells + ccl_ws.comp_offset[c];
        double sx = 0.0, sy = 0.0;
        for (int32_t k = 0; k < sz; ++k) {
            const int iy = cells[k] / RPC_GRID_NX;
            const int ix = cells[k] - iy * RPC_GRID_NX;
            sx += grid_cell_center_x(ix);
            sy += grid_cell_center_y(iy);
        }
        const double px_m = sx / static_cast<double>(sz);
        const double py_m = sy / static_cast<double>(sz);
        RpcSceneStructure det{};
        det.label = RPC_STRUCT_POLE_EXEMPT;
        det.sid_num = 0;
        det.cx_m = static_cast<float>(px_m);
        det.cy_m = static_cast<float>(py_m);
        det.l_maj_m = 0.8f;
        det.l_min_m = 0.8f;
        det.angle_rad = 0.0f;
        det.area_m2 = static_cast<float>(static_cast<double>(sz) * (kGridCellSize * kGridCellSize));
        det.eig_ratio = 1.0f;
        det.min_d_center_m = static_cast<float>(std::fabs(px_m - center_at_y(py_m)));
        push_struct(det);
    }

    // 4) Disjoint Road Objects & Hard-Guarded Shoulder Vehicles
    extract_ccl_grid(road_obj_mask_, 2, 2, ccl_ws);
    for (int32_t c = 0; c < ccl_ws.num_components; ++c) {
        const int32_t sz = ccl_ws.comp_size[c];
        if (sz < 4) continue;
        const PcaStats pca = compute_component_pca(ccl_ws.cells + ccl_ws.comp_offset[c], sz, kappa_ema);
        RpcSceneStructure det{};
        det.label = (pca.min_d_center_m <= kHardInnerGateM) ? RPC_STRUCT_HARD_GUARD : RPC_STRUCT_ROAD_OBJECT;
        det.sid_num = 0;
        det.cx_m = static_cast<float>(pca.cx_m);
        det.cy_m = static_cast<float>(pca.cy_m);
        det.l_maj_m = static_cast<float>(pca.l_maj_m);
        det.l_min_m = static_cast<float>(pca.l_min_m);
        det.angle_rad = static_cast<float>(pca.angle_rad);
        det.area_m2 = static_cast<float>(pca.area_m2);
        det.eig_ratio = static_cast<float>(pca.eig_ratio);
        det.min_d_center_m = static_cast<float>(pca.min_d_center_m);
        push_struct(det);
    }

    // 4B) Oriented-Box Overlap / Containment Guard (1:1 mirror of road_corridor.py)
    // Priority: HARD_GUARD(5) > BUILDING(4) > WALL(3) > ROAD_OBJECT(2) > FOLIAGE_CURB(1); POLE_EXEMPT independent.
    auto struct_prio = [](int32_t lbl) -> int32_t {
        switch (lbl) {
            case RPC_STRUCT_HARD_GUARD:   return 5;
            case RPC_STRUCT_BUILDING:     return 4;
            case RPC_STRUCT_WALL:         return 3;
            case RPC_STRUCT_ROAD_OBJECT:  return 2;
            case RPC_STRUCT_FOLIAGE_CURB: return 1;
            default:                      return 0;
        }
    };
    auto point_in_obb = [](float px, float py, const RpcSceneStructure& box, float pad) -> bool {
        const float dx = px - box.cx_m;
        const float dy = py - box.cy_m;
        const float ca = std::cos(box.angle_rad);
        const float sa = std::sin(box.angle_rad);
        const float u = std::fabs(dx * ca + dy * sa);
        const float v = std::fabs(-dx * sa + dy * ca);
        return (u <= 0.5f * box.l_maj_m + pad) && (v <= 0.5f * box.l_min_m + pad);
    };
    auto boxes_overlap = [&](const RpcSceneStructure& a, const RpcSceneStructure& b) -> bool {
        if (point_in_obb(b.cx_m, b.cy_m, a, 0.25f) || point_in_obb(a.cx_m, a.cy_m, b, 0.25f)) {
            return true;
        }
        const float ca = std::cos(b.angle_rad);
        const float sa = std::sin(b.angle_rad);
        const float hu = 0.35f * b.l_maj_m;
        return point_in_obb(b.cx_m + hu * ca, b.cy_m + hu * sa, a, 0.0f) &&
               point_in_obb(b.cx_m - hu * ca, b.cy_m - hu * sa, a, 0.0f);
    };

    RpcSceneStructure non_poles[RPC_MAX_STRUCTURES];
    RpcSceneStructure poles[RPC_MAX_STRUCTURES];
    int32_t n_np = 0, n_po = 0;
    for (int32_t i = 0; i < out_num_structs; ++i) {
        if (out_structs[i].label == RPC_STRUCT_POLE_EXEMPT) {
            poles[n_po++] = out_structs[i];
        } else {
            non_poles[n_np++] = out_structs[i];
        }
    }
    std::sort(non_poles, non_poles + n_np, [&](const RpcSceneStructure& a, const RpcSceneStructure& b) {
        const int32_t pa = struct_prio(a.label);
        const int32_t pb = struct_prio(b.label);
        if (pa != pb) return pa > pb;
        return a.area_m2 > b.area_m2;
    });
    int32_t out_n = 0;
    for (int32_t i = 0; i < n_np; ++i) {
        bool dup = false;
        for (int32_t k = 0; k < out_n; ++k) {
            if (boxes_overlap(out_structs[k], non_poles[i])) {
                dup = true;
                break;
            }
        }
        if (!dup && out_n < RPC_MAX_STRUCTURES) {
            out_structs[out_n++] = non_poles[i];
        }
    }
    for (int32_t i = 0; i < n_po && out_n < RPC_MAX_STRUCTURES; ++i) {
        out_structs[out_n++] = poles[i];
    }
    out_num_structs = out_n;

    // Write semantic wall, building & foliage curb labels into cell_class
    for (int i = 0; i < RPC_GRID_CELLS; ++i) {
        if (out_wall_mask[i] != 0) cell_class[i] = RPC_CLUTTER_GUARDRAIL;
        if (out_bldg_mask[i] != 0) cell_class[i] = RPC_CLUTTER_BUILDING;
        if (out_foliage_curb_mask[i] != 0) cell_class[i] = RPC_CLUTTER_FOLIAGE;
    }
}

}  // namespace rpc
