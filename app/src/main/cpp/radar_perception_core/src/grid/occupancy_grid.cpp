#include "occupancy_grid.hpp"
#include "grid_constants.hpp"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>

namespace rpc {

namespace {
constexpr float kRayFracs[6] = {0.20f, 0.35f, 0.50f, 0.65f, 0.78f, 0.88f};
}  // namespace

StaticOccupancyGrid::StaticOccupancyGrid(const SensorProfile& profile)
    : profile_(profile) {
    reset();
}

void StaticOccupancyGrid::reset() {
    std::memset(grid_buf_, 0, sizeof(grid_buf_));
    cur_buf_ = 0;
    std::memset(cell_class_, RPC_CLUTTER_NOISE, sizeof(cell_class_));
    std::memset(mature_mask_, 0, sizeof(mature_mask_));
    std::memset(cell_pt_head_, -1, sizeof(cell_pt_head_));
    num_active_cells_ = 0;
    num_static_tracks_ = 0;
    next_static_tid_ = RPC_STATIC_TID_START;
    const float nan_f = std::numeric_limits<float>::quiet_NaN();
    left_guardrail_x_ = nan_f;
    right_guardrail_x_ = nan_f;
    structure_analyzer_.reset();
}

const uint8_t* StaticOccupancyGrid::get_warped_zone_grid(const RpcEgoState& ego) {
    return structure_analyzer_.get_warped_zone_grid(ego);
}

const uint8_t* StaticOccupancyGrid::get_mature_static_mask() {
    const float* log_odds = grid_buf_[cur_buf_][kLogOdds];
    const float* hits = grid_buf_[cur_buf_][kHits];
    std::memset(mature_mask_, 0, sizeof(mature_mask_));

    for (int iy = 0; iy < RPC_GRID_NY; ++iy) {
        const int row = iy * RPC_GRID_NX;
        for (int ix = 0; ix < RPC_GRID_NX; ++ix) {
            const int idx = row + ix;
            if (log_odds[idx] >= 2.2f && hits[idx] >= 2.5f) {
                mature_mask_[idx] = 1;
                if (iy > 0) mature_mask_[idx - RPC_GRID_NX] = 1;
                if (iy + 1 < RPC_GRID_NY) mature_mask_[idx + RPC_GRID_NX] = 1;
                if (ix > 0) mature_mask_[idx - 1] = 1;
                if (ix + 1 < RPC_GRID_NX) mature_mask_[idx + 1] = 1;
            }
        }
    }
    return mature_mask_;
}

void StaticOccupancyGrid::warp_grid(double dx, double dy, double dyaw) {
    if (std::fabs(dx) < 1e-4 && std::fabs(dy) < 1e-4 && std::fabs(dyaw) < 1e-5) {
        return;
    }
    const int next_buf = 1 - cur_buf_;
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
            const int dst_idx = row_dst + ix;
            if (grid_in_bounds(src_iy, src_ix)) {
                const int src_idx = src_iy * RPC_GRID_NX + src_ix;
                for (int ch = 0; ch < kChannels; ++ch) {
                    grid_buf_[next_buf][ch][dst_idx] = grid_buf_[cur_buf_][ch][src_idx];
                }
            } else {
                for (int ch = 0; ch < kChannels; ++ch) {
                    grid_buf_[next_buf][ch][dst_idx] = 0.0f;
                }
            }
        }
    }
    cur_buf_ = next_buf;
}

void StaticOccupancyGrid::update(
    int32_t num_points,
    const float* xr,
    const float* yr,
    const float* zr_up,
    PointAnnotationsBuf& annotations,
    const RpcEgoState& ego,
    float dt_s,
    RoadCorridorBuf& out_corridor,
    RpcTrackOutput* out_static_tracks,
    int32_t& out_num_static_tracks,
    StaticPromotion* out_promotions,
    int32_t& out_num_promotions,
    bool build_snapshot,
    float* out_occ_prob,
    uint8_t* out_cell_class,
    const DynamicFootprint* dyn_footprints,
    int32_t num_dyn_footprints
) {
    out_num_static_tracks = 0;
    out_num_promotions = 0;
    const int32_t n = (num_points > RPC_MAX_POINTS) ? RPC_MAX_POINTS : ((num_points < 0) ? 0 : num_points);

    // 1. Ego-motion warp (skipped at ZUPT standstill for zero drift)
    if (ego.is_standstill == 0) {
        const double dx = static_cast<double>(ego.delta_x_m);
        const double dy = static_cast<double>(ego.delta_y_m);
        const double dyaw = static_cast<double>(ego.delta_yaw_rad);
        warp_grid(dx, dy, dyaw);
        const double c = std::cos(dyaw);
        const double s = std::sin(dyaw);
        for (int32_t i = 0; i < num_static_tracks_; ++i) {
            StaticTrackSlot& st = static_tracks_[i];
            warp_xy_forward(st.x, st.y, dx, dy, c, s, st.x, st.y);
            warp_xy_forward(st.init_x_warped, st.init_y_warped, dx, dy, c, s, st.init_x_warped, st.init_y_warped);
        }
    }

    float* log_odds = grid_buf_[cur_buf_][kLogOdds];
    float* hits = grid_buf_[cur_buf_][kHits];
    float* snr_mean = grid_buf_[cur_buf_][kSnrMean];
    float* snr_var = grid_buf_[cur_buf_][kSnrVar];
    float* z_w_sum = grid_buf_[cur_buf_][kZWSum];
    float* z_val_sum = grid_buf_[cur_buf_][kZValSum];
    float* micro_dop_sq = grid_buf_[cur_buf_][kMicroDopSq];

    // 2. Gentle temporal decay
    for (int i = 0; i < RPC_GRID_CELLS; ++i) {
        log_odds[i] *= 0.965f;
        hits[i] *= 0.97f;
    }

    // 2B. Part A Zero-Overlap Carve-Out: clear stale static log_odds inside confirmed moving D* footprints
    // so moving trucks/cars leave zero static S* or HARD_GUARD wake behind them.
    if (dyn_footprints != nullptr && num_dyn_footprints > 0) {
        for (int32_t fi = 0; fi < num_dyn_footprints; ++fi) {
            const DynamicFootprint& fp = dyn_footprints[fi];
            const double hdg = static_cast<double>(fp.orientation_deg) * kDegToRad;
            const double ux_h = std::sin(hdg);
            const double uy_h = std::cos(hdg);
            const double hl = 0.5 * std::max(static_cast<double>(fp.major_size), 1.4) + 0.45;
            const double hw = 0.5 * std::max(static_cast<double>(fp.minor_size), 1.0) + 0.45;
            const double r_bb = std::hypot(hl, hw);
            const int ix0 = std::max(0, static_cast<int>(std::floor((static_cast<double>(fp.x) - r_bb - kGridXMin) * kGridInvCellSize)));
            const int ix1 = std::min(RPC_GRID_NX - 1, static_cast<int>(std::ceil((static_cast<double>(fp.x) + r_bb - kGridXMin) * kGridInvCellSize)));
            const int iy0 = std::max(0, static_cast<int>(std::floor((static_cast<double>(fp.y) - r_bb - kGridYMin) * kGridInvCellSize)));
            const int iy1 = std::min(RPC_GRID_NY - 1, static_cast<int>(std::ceil((static_cast<double>(fp.y) + r_bb - kGridYMin) * kGridInvCellSize)));
            for (int iy = iy0; iy <= iy1; ++iy) {
                const double cy_m = grid_cell_center_y(iy);
                const double dy_c = cy_m - static_cast<double>(fp.y);
                for (int ix = ix0; ix <= ix1; ++ix) {
                    const double cx_m = grid_cell_center_x(ix);
                    const double dx_c = cx_m - static_cast<double>(fp.x);
                    if (std::fabs(dx_c * ux_h + dy_c * uy_h) <= hl &&
                        std::fabs(dx_c * uy_h - dy_c * ux_h) <= hw) {
                        const int cidx = iy * RPC_GRID_NX + ix;
                        if (log_odds[cidx] > 0.0f) {
                            log_odds[cidx] = 0.0f;
                        }
                        hits[cidx] *= 0.25f;
                    }
                }
            }
        }
    }

    // Clear previous frame's sparse cell->point lists in O(num_active_cells_)
    for (int32_t k = 0; k < num_active_cells_; ++k) {
        cell_pt_head_[active_cells_[k]] = -1;
    }
    num_active_cells_ = 0;

    // Dynamic-First Point Claiming: any low-Doppler point sitting inside a moving D* OBB belongs to D*,
    // never to the static DOGMa grid (prevents braking trucks/cars from spawning S* ghosts).
    uint8_t dyn_claimed[RPC_MAX_POINTS]{};
    if (dyn_footprints != nullptr && num_dyn_footprints > 0 && n > 0) {
        for (int32_t fi = 0; fi < num_dyn_footprints; ++fi) {
            const DynamicFootprint& fp = dyn_footprints[fi];
            const double hdg = static_cast<double>(fp.orientation_deg) * kDegToRad;
            const double ux_h = std::sin(hdg);
            const double uy_h = std::cos(hdg);
            const double hl = 0.5 * std::max(static_cast<double>(fp.major_size), 1.4) + 0.55;
            const double hw = 0.5 * std::max(static_cast<double>(fp.minor_size), 1.0) + 0.55;
            for (int32_t i = 0; i < n; ++i) {
                if (dyn_claimed[i] != 0) continue;
                const uint8_t mc = annotations.motion_class[i];
                if (mc != RPC_MOTION_STATIC && mc != RPC_MOTION_JITTER_AMBIGUOUS) continue;
                const double dx_p = static_cast<double>(xr[i]) - static_cast<double>(fp.x);
                const double dy_p = static_cast<double>(yr[i]) - static_cast<double>(fp.y);
                if (std::fabs(dx_p * ux_h + dy_p * uy_h) <= hl &&
                    std::fabs(dx_p * uy_h - dy_p * ux_h) <= hw) {
                    dyn_claimed[i] = 1;
                }
            }
        }
    }

    // 3. Free-space ray carving + occupied cell updates for static non-multipath points
    // Note: Do ray carving first (matching Python order before occupied cell hit additions).
    for (int32_t i = 0; i < n; ++i) {
        if (dyn_claimed[i] != 0) continue;
        const uint8_t mc = annotations.motion_class[i];
        if ((mc != RPC_MOTION_STATIC && mc != RPC_MOTION_JITTER_AMBIGUOUS) ||
            annotations.multipath_flag[i] != RPC_MULTIPATH_NONE ||
            annotations.clutter_hint[i] == RPC_CLUTTER_NOISE) {
            continue;
        }
        const double sx = static_cast<double>(xr[i]);
        const double sy = static_cast<double>(yr[i]);
        const int ix = world_to_ix(sx);
        const int iy = world_to_iy(sy);
        if (!grid_in_bounds(iy, ix)) continue;

        if (annotations.range_m[i] >= 4.0f) {
            for (int f = 0; f < 6; ++f) {
                const int fx = static_cast<int>(std::floor((xr[i] * kRayFracs[f] - static_cast<float>(kGridXMin)) * static_cast<float>(kGridInvCellSize)));
                const int fy = static_cast<int>(std::floor((yr[i] * kRayFracs[f] - static_cast<float>(kGridYMin)) * static_cast<float>(kGridInvCellSize)));
                if (grid_in_bounds(fy, fx)) {
                    log_odds[fy * RPC_GRID_NX + fx] -= 0.14f;
                }
            }
        }
    }

    for (int32_t i = 0; i < n; ++i) {
        if (dyn_claimed[i] != 0) continue;
        const uint8_t mc = annotations.motion_class[i];
        if ((mc != RPC_MOTION_STATIC && mc != RPC_MOTION_JITTER_AMBIGUOUS) ||
            annotations.multipath_flag[i] != RPC_MULTIPATH_NONE ||
            annotations.clutter_hint[i] == RPC_CLUTTER_NOISE) {
            continue;
        }
        const int ix = world_to_ix(static_cast<double>(xr[i]));
        const int iy = world_to_iy(static_cast<double>(yr[i]));
        if (!grid_in_bounds(iy, ix)) continue;

        const int cell = iy * RPC_GRID_NX + ix;
        if (cell_pt_head_[cell] < 0) {
            active_cells_[num_active_cells_++] = cell;
        }
        pt_next_[i] = cell_pt_head_[cell];
        cell_pt_head_[cell] = i;

        const double ex = static_cast<double>(annotations.excess_snr_db[i]);
        const double l_hit = clamp_d(1.45 + 0.14 * ex, 0.75, 2.8);
        log_odds[cell] = static_cast<float>(std::min(8.0, static_cast<double>(log_odds[cell]) + l_hit));
        const double h_prev = static_cast<double>(hits[cell]);
        hits[cell] = static_cast<float>(std::min(50.0, h_prev + 1.0));

        const double wvr = static_cast<double>(annotations.world_vr_mps[i]);
        if (h_prev < 0.5) {
            snr_mean[cell] = static_cast<float>(ex);
            snr_var[cell] = 0.0f;
            micro_dop_sq[cell] = static_cast<float>(wvr * wvr);
        } else {
            constexpr double kAlpha = 0.25;
            const double diff = ex - static_cast<double>(snr_mean[cell]);
            snr_mean[cell] = static_cast<float>(static_cast<double>(snr_mean[cell]) + kAlpha * diff);
            snr_var[cell] = static_cast<float>((1.0 - kAlpha) * static_cast<double>(snr_var[cell]) + kAlpha * (diff * diff));
            micro_dop_sq[cell] = static_cast<float>((1.0 - kAlpha) * static_cast<double>(micro_dop_sq[cell]) + kAlpha * (wvr * wvr));
        }

        const double wz = static_cast<double>(annotations.z_trust_weight[i]);
        if (wz > 0.05) {
            z_w_sum[cell] = static_cast<float>(std::min(20.0, static_cast<double>(z_w_sum[cell]) + wz));
            z_val_sum[cell] = static_cast<float>(static_cast<double>(z_val_sum[cell]) + wz * static_cast<double>(zr_up[i]));
        }
    }

    // 4. Clamp log_odds & Semantic Cell Classification
    const RpcProfile& p = profile_.raw();
    const double ego_spd_mps = std::hypot(static_cast<double>(ego.vx_right_mps), static_cast<double>(ego.vy_fwd_mps));
    const double eff_micro_dop_min = std::max(
        static_cast<double>(p.foliage_micro_doppler_min_mps),
        0.25 + 0.04 * ego_spd_mps
    );

    for (int i = 0; i < RPC_GRID_CELLS; ++i) {
        log_odds[i] = clamp_f(log_odds[i], -3.0f, 8.0f);
        cell_class_[i] = RPC_CLUTTER_NOISE;
        obstacle_cand_mask_[i] = 0;

        if (log_odds[i] < 2.0f || hits[i] < 2.2f) continue;

        const double zw = static_cast<double>(z_w_sum[i]);
        const double z_mean = static_cast<double>(z_val_sum[i]) / std::max(zw, 1e-5);
        if (zw >= 1.2 && z_mean >= static_cast<double>(p.overhead_z_min_m)) {
            cell_class_[i] = RPC_CLUTTER_OVERHEAD_SIGN;
            continue;
        }

        const double md_rms = std::sqrt(std::max(static_cast<double>(micro_dop_sq[i]), 0.0));
        const bool high_speckle = snr_var[i] >= p.foliage_snr_var_min_db2;
        const bool high_md = md_rms >= eff_micro_dop_min;
        const bool is_foliage =
            ((snr_mean[i] <= p.foliage_excess_snr_max_db) && (high_speckle || high_md)) ||
            ((snr_mean[i] <= 3.5f) && high_speckle && high_md);

        if (is_foliage) {
            cell_class_[i] = RPC_CLUTTER_FOLIAGE;
        } else {
            cell_class_[i] = RPC_CLUTTER_OBJECT;
            obstacle_cand_mask_[i] = 1;
        }
    }

    // 4B. Stage 2A-2: Structural Scene Analysis (Walls, Buildings, POLE_EXEMPT & Dynamic Road Corridor)
    double left_walls[RPC_MAX_STRUCTURES * 2];
    double right_walls[RPC_MAX_STRUCTURES * 2];
    int32_t n_left_walls = 0;
    int32_t n_right_walls = 0;

    structure_analyzer_.analyze(
        obstacle_cand_mask_, log_odds, hits, snr_mean, snr_var,
        cell_class_, ego, ccl_ws_, out_corridor,
        left_walls, n_left_walls, right_walls, n_right_walls
    );

    // 5. Fast Gap-Bridging CCL over remaining obstacle candidate cells (dy=2, dx=1)
    extract_ccl_grid(obstacle_cand_mask_, 2, 1, ccl_ws_);

    // 6. Separate Residual Guardrails from Static Obstacles
    ObsDetection obs_dets[RPC_MAX_STATIC_TRACKS];
    int32_t num_obs_dets = 0;
    int32_t pt_pool_cursor = 0;

    for (int32_t c = 0; c < ccl_ws_.num_components; ++c) {
        const int32_t sz = ccl_ws_.comp_size[c];
        const int32_t* cells = ccl_ws_.cells + ccl_ws_.comp_offset[c];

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

        // Residual guardrail heuristic
        if (span_y >= 4.5 && span_x <= 2.6 && std::fabs(cx_m) >= 2.2 && std::fabs(cx_m) <= 14.0) {
            for (int32_t k = 0; k < sz; ++k) cell_class_[cells[k]] = RPC_CLUTTER_GUARDRAIL;
            if (cx_m < 0.0) {
                if (n_left_walls < RPC_MAX_STRUCTURES * 2) left_walls[n_left_walls++] = cx_m;
            } else {
                if (n_right_walls < RPC_MAX_STRUCTURES * 2) right_walls[n_right_walls++] = cx_m;
            }
            continue;
        }

        const int b_idx = clamp_i(rint_to_int(cy_m) - 1, 0, RPC_N_Y_BINS - 1);
        const double xc_here = static_cast<double>(out_corridor.x_center_m[b_idx]);
        double min_d_c = std::numeric_limits<double>::infinity();
        for (int32_t k = 0; k < sz; ++k) {
            const int ix = cells[k] % RPC_GRID_NX;
            const double d = std::fabs(grid_cell_center_x(ix) - xc_here);
            if (d < min_d_c) min_d_c = d;
        }
        const bool in_path = (min_d_c <= SceneStructureAnalyzer::kHardInnerGateM);
        if (max_lo < (in_path ? 2.0 : 2.6)) continue;

        if (!in_path) {
            const int c_iy = clamp_i(world_to_iy(cy_m), 0, RPC_GRID_NY - 1);
            const int c_ix = clamp_i(world_to_ix(cx_m), 0, RPC_GRID_NX - 1);
            const uint8_t z_here = out_corridor.zone_grid[c_iy * RPC_GRID_NX + c_ix];
            if (z_here == RPC_ZONE_BEYOND_STRUCTURE || std::fabs(cx_m - xc_here) > 7.5) {
                continue;
            }
            if (z_here == RPC_ZONE_ROAD_BOUNDARY && sz <= 2 && mean_ex_snr < 6.8) {
                double h_sum = 0.0;
                for (int32_t k = 0; k < sz; ++k) h_sum += static_cast<double>(hits[cells[k]]);
                if (h_sum / static_cast<double>(sz) <= 2.8) {
                    continue;
                }
            }
        }

        if (!in_path && sz == 1 && mean_ex_snr < -1.5) {
            cell_class_[cells[0]] = RPC_CLUTTER_NOISE;
            continue;
        }

        if (num_obs_dets >= RPC_MAX_STATIC_TRACKS) continue;

        const int32_t pt_off = pt_pool_cursor;
        for (int32_t k = 0; k < sz; ++k) {
            for (int32_t p_i = cell_pt_head_[cells[k]]; p_i >= 0; p_i = pt_next_[p_i]) {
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
        d.cell_offset = ccl_ws_.comp_offset[c];
        d.cell_count = sz;
    }

    // Update smoothed guardrail lateral lines
    if (n_left_walls > 0) {
        double lw = left_walls[0];
        for (int32_t i = 1; i < n_left_walls; ++i) {
            if (left_walls[i] > lw) lw = left_walls[i];
        }
        left_guardrail_x_ = !is_finite_f(left_guardrail_x_)
                                ? static_cast<float>(lw)
                                : static_cast<float>(0.25 * lw + 0.75 * static_cast<double>(left_guardrail_x_));
    }
    if (n_right_walls > 0) {
        double rw = right_walls[0];
        for (int32_t i = 1; i < n_right_walls; ++i) {
            if (right_walls[i] < rw) rw = right_walls[i];
        }
        right_guardrail_x_ = !is_finite_f(right_guardrail_x_)
                                 ? static_cast<float>(rw)
                                 : static_cast<float>(0.25 * rw + 0.75 * static_cast<double>(right_guardrail_x_));
    }

    // 7. World-Anchored Static Object ID Association + Cross-Cell Motion Promotion
    uint8_t matched_det[RPC_MAX_STATIC_TRACKS]{};
    StaticTrackSlot surviving[RPC_MAX_STATIC_TRACKS];
    int32_t num_surviving = 0;

    for (int32_t i = 0; i < num_static_tracks_; ++i) {
        StaticTrackSlot st = static_tracks_[i];
        int32_t best_j = -1;
        double best_d = 2.25;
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
            st.x = 0.50 * det.x + 0.50 * st.x;
            st.y = 0.50 * det.y + 0.50 * st.y;
            st.major_size = 0.3 * det.major + 0.7 * st.major_size;
            st.minor_size = 0.3 * det.minor + 0.7 * st.minor_size;
            st.orientation_deg = det.ori;
            st.excess_snr_mean = 0.3 * det.snr + 0.7 * st.excess_snr_mean;
            st.age += 1;
            st.hits += 1;
            st.misses = 0;

            // Cross-Cell Motion Promotion check (perpendicular zero-Doppler crossing target ONLY!)
            if (!st.promoted && st.age >= 5 && st.hits >= 5 &&
                st.major_size < 3.0 && det.major < 3.0 && best_d <= 0.85) {
                if (ego_spd_mps <= 3.5 && st.y >= 1.5 && st.y <= 22.0) {
                    const int b_idx_p = clamp_i(rint_to_int(st.y) - 1, 0, RPC_N_Y_BINS - 1);
                    const double xc_p = static_cast<double>(out_corridor.x_center_m[b_idx_p]);
                    const int g_ix_p = world_to_ix(st.x);
                    const int g_iy_p = world_to_iy(st.y);
                    const bool in_road_zone =
                        grid_in_bounds(g_iy_p, g_ix_p) &&
                        (out_corridor.zone_grid[g_iy_p * RPC_GRID_NX + g_ix_p] == RPC_ZONE_DRIVABLE_ROAD) &&
                        (cell_class_[g_iy_p * RPC_GRID_NX + g_ix_p] == RPC_CLUTTER_OBJECT);
                    if (in_road_zone && std::fabs(st.x - xc_p) <= 3.8) {
                        const double disp_x = st.x - st.init_x_warped;
                        const double disp_y = st.y - st.init_y_warped;
                        const double disp_tot = std::hypot(disp_x, disp_y);
                        const double elapsed = std::max(static_cast<double>(st.age) * static_cast<double>(dt_s), 0.25);
                        const double vx_est = disp_x / elapsed;
                        const double vy_est = disp_y / elapsed;
                        const double spd_est = disp_tot / elapsed;
                        if (std::fabs(disp_x) >= 0.85 &&
                            std::fabs(vx_est) >= 0.70 &&
                            std::fabs(disp_x) >= 1.15 * std::fabs(disp_y) &&
                            spd_est >= 0.75 && spd_est <= 4.2) {
                            if (out_num_promotions < RPC_MAX_STATIC_TRACKS) {
                                out_promotions[out_num_promotions++] = {st.x, st.y, vx_est, vy_est};
                            }
                            st.promoted = true;
                            // Clean S* -> D* handoff: clear underlying DOGMa cells & stop emitting S*
                            for (int32_t k = 0; k < det.cell_count; ++k) {
                                const int32_t cidx = ccl_ws_.cells[det.cell_offset + k];
                                log_odds[cidx] = 0.0f;
                                hits[cidx] = 0.0f;
                            }
                            continue;
                        }
                    }
                }
            }

            for (int32_t k = 0; k < det.pt_count; ++k) {
                const int32_t p_i = comp_pt_pool_[det.pt_offset + k];
                annotations.assigned_track_id[p_i] = st.tid;
                annotations.clutter_hint[p_i] = RPC_CLUTTER_OBJECT;
            }

            if (num_surviving < RPC_MAX_STATIC_TRACKS) surviving[num_surviving++] = st;

            if (st.hits >= 4 && out_num_static_tracks < RPC_MAX_STATIC_TRACKS) {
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
            st.misses += 1;
            st.age += 1;
            const int g_ix = world_to_ix(st.x);
            const int g_iy = world_to_iy(st.y);
            bool reclassified = false;
            if (grid_in_bounds(g_iy, g_ix)) {
                const int idx = g_iy * RPC_GRID_NX + g_ix;
                const uint8_t cc = cell_class_[idx];
                if (cc == RPC_CLUTTER_FOLIAGE || cc == RPC_CLUTTER_OVERHEAD_SIGN ||
                    cc == RPC_CLUTTER_GUARDRAIL || cc == RPC_CLUTTER_BUILDING ||
                    out_corridor.zone_grid[idx] == RPC_ZONE_BEYOND_STRUCTURE) {
                    reclassified = true;
                }
            }
            const int32_t max_miss = (st.hits >= 4) ? 8 : 2;
            if (!reclassified && st.misses <= max_miss &&
                std::fabs(st.x) <= 7.5 && st.y >= 1.0 && st.y <= kGridYMax) {
                if (num_surviving < RPC_MAX_STATIC_TRACKS) surviving[num_surviving++] = st;
                if (st.hits >= 4 && st.misses <= 4 && out_num_static_tracks < RPC_MAX_STATIC_TRACKS) {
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

    // Spawn new static track slots for unmatched obstacle components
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

    // Write cell-level clutter hints back to unassigned static points
    for (int32_t k = 0; k < num_active_cells_; ++k) {
        const int32_t cell = active_cells_[k];
        const uint8_t cc = cell_class_[cell];
        if (cc == RPC_CLUTTER_FOLIAGE || cc == RPC_CLUTTER_OVERHEAD_SIGN ||
            cc == RPC_CLUTTER_GUARDRAIL || cc == RPC_CLUTTER_BUILDING) {
            for (int32_t p_i = cell_pt_head_[cell]; p_i >= 0; p_i = pt_next_[p_i]) {
                if (annotations.assigned_track_id[p_i] < 0) {
                    annotations.clutter_hint[p_i] = cc;
                }
            }
        }
    }

    // Optional occupancy probability snapshot
    if (build_snapshot) {
        if (out_occ_prob != nullptr) {
            for (int i = 0; i < RPC_GRID_CELLS; ++i) {
                out_occ_prob[i] = 1.0f / (1.0f + std::exp(-log_odds[i]));
            }
        }
        if (out_cell_class != nullptr) {
            std::memcpy(out_cell_class, cell_class_, RPC_GRID_CELLS);
        }
    }
}

}  // namespace rpc
