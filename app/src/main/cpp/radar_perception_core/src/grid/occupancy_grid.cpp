/**
 * ========================================================================================
 * Stage 2A: 7-Channel 2D DOGMa Occupancy Grid Impl (`src/grid/occupancy_grid.cpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Maintains the persistent 120 x 160 (0.5 m resolution) static occupancy grid using a
 *   double-buffered Structure-of-Arrays layout (`grid_buf_[2][7][19200]`), ego-warps it
 *   each frame, carves out free space along valid rays and moving dynamic footprints,
 *   classifies overhead signs & foliage, runs Stage 2A-2 scene structure analysis, and
 *   delegates static object tracking (`S10001+`) to `StaticObjectTracker`.
 *
 * HOW IT WORKS:
 *   1. Inverse rigid-body pull-warp into the ping-pong buffer (skipped at ZUPT standstill
 *      for guaranteed 0.00 m drift).
 *   2. Gentle log-odds / hit decay + Dynamic-First OBB carve-out under moving D1.. tracks.
 *   3. Free-space ray carving pass (`ray_fracs[6]`), then hit accumulation + running EMA
 *      statistics (`snr_mean`, `snr_var`, `micro_dop_sq`, Z-trust weighted elevation).
 *   4. Per-cell clutter labeling (`OVERHEAD_SIGN`, `FOLIAGE`, `OBJECT`).
 *   5. Calls `structure_analyzer_.analyze(...)` then `static_tracker_.update(...)`,
 *      updates smoothed left/right guardrail lines, and back-writes cell hints to points.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/grid/occupancy_grid.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.grid`
 * ========================================================================================
 */

#include "occupancy_grid.hpp"
#include "grid_constants.hpp"
#include "tuning_params.hpp"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>

namespace rpc {

StaticOccupancyGrid::StaticOccupancyGrid(const SensorProfile& profile)
    : profile_(profile) {
    reset();
}

/** Clears both ping-pong grid buffers, reverse point list, static tracker, and scene priors. */
void StaticOccupancyGrid::reset() {
    std::memset(grid_buf_, 0, sizeof(grid_buf_));
    cur_buf_ = 0;
    std::memset(cell_class_, RPC_CLUTTER_NOISE, sizeof(cell_class_));
    std::memset(mature_mask_, 0, sizeof(mature_mask_));
    std::memset(cell_pt_head_, -1, sizeof(cell_pt_head_));
    num_active_cells_ = 0;
    static_tracker_.reset();
    const float nan_f = std::numeric_limits<float>::quiet_NaN();
    left_guardrail_x_ = nan_f;
    right_guardrail_x_ = nan_f;
    structure_analyzer_.reset();
}

const uint8_t* StaticOccupancyGrid::get_warped_zone_grid(const RpcEgoState& ego) {
    return structure_analyzer_.get_warped_zone_grid(ego);
}

/**
 * Builds and returns a 1-cell 4-connected dilated mask of mature static cells
 * (`log_odds >= mature_log_odds` and `hits >= mature_hits`) for Stage 1 BPM/leakage veto.
 */
const uint8_t* StaticOccupancyGrid::get_mature_static_mask() {
    const OccupancyGridTuning& t = kTuning.grid;
    const float* log_odds = grid_buf_[cur_buf_][kLogOdds];
    const float* hits = grid_buf_[cur_buf_][kHits];
    std::memset(mature_mask_, 0, sizeof(mature_mask_));

    // Build 1-cell 4-connected dilated mask of confirmed static cells for Stage 1 BPM/leakage veto
    for (int iy = 0; iy < RPC_GRID_NY; ++iy) {
        const int row = iy * RPC_GRID_NX;
        for (int ix = 0; ix < RPC_GRID_NX; ++ix) {
            const int idx = row + ix;
            if (log_odds[idx] >= t.mature_log_odds && hits[idx] >= t.mature_hits) {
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

/**
 * Executes an exact inverse rigid-body pull-warp from `grid_buf_[cur_buf_]` into the
 * alternate buffer using IEEE round-half-to-even (`rint_to_int`) to match NumPy parity.
 */
void StaticOccupancyGrid::warp_grid(double dx, double dy, double dyaw) {
    if (std::fabs(dx) < 1e-4 && std::fabs(dy) < 1e-4 && std::fabs(dyaw) < 1e-5) {
        return;
    }
    // Ping-pong into alternate buffer to perform exact inverse rigid-body pull-warp without aliasing
    const int next_buf = 1 - cur_buf_;
    const double c = std::cos(dyaw);
    const double s = std::sin(dyaw);

    for (int iy = 0; iy < RPC_GRID_NY; ++iy) {
        const double gy = grid_cell_center_y(iy);
        const int row_dst = iy * RPC_GRID_NX;
        for (int ix = 0; ix < RPC_GRID_NX; ++ix) {
            const double gx = grid_cell_center_x(ix);
            // Inverse transform in Radar ISO (+X right, +Y fwd, CCW+ yaw):
            //   x_old = x_new*cos(dpsi) - y_new*sin(dpsi) + dx
            //   y_old = x_new*sin(dpsi) + y_new*cos(dpsi) + dy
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

/**
 * Runs one full Stage 2A + 2A-2 tick: ego warp, decay, dynamic carve-out, ray carving,
 * log-odds & EMA updates, clutter classification, structure analysis, static tracking,
 * and optional probability snapshot export (skips 19,200 `exp()` calls when unneeded).
 */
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
    const OccupancyGridTuning& t = kTuning.grid;
    const int32_t n = (num_points > RPC_MAX_POINTS) ? RPC_MAX_POINTS : ((num_points < 0) ? 0 : num_points);
    const double ego_spd_mps = std::hypot(static_cast<double>(ego.vx_right_mps), static_cast<double>(ego.vy_fwd_mps));

    // 1. Ego-motion warp (skipped at ZUPT standstill for guaranteed 0.00 m drift)
    if (ego.is_standstill == 0) {
        const double dx = static_cast<double>(ego.delta_x_m);
        const double dy = static_cast<double>(ego.delta_y_m);
        const double dyaw = static_cast<double>(ego.delta_yaw_rad);
        warp_grid(dx, dy, dyaw);
        static_tracker_.warp_ego(dx, dy, dyaw);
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
        log_odds[i] *= t.decay_log_odds;
        hits[i] *= t.decay_hits;
    }

    // 2B. Dynamic-First OBB carve-out: clear stale static evidence under confirmed moving D* tracks
    if (dyn_footprints != nullptr && num_dyn_footprints > 0) {
        for (int32_t fi = 0; fi < num_dyn_footprints; ++fi) {
            const DynamicFootprint& fp = dyn_footprints[fi];
            const double hdg = static_cast<double>(fp.orientation_deg) * kDegToRad;
            const double ux_h = std::sin(hdg);
            const double uy_h = std::cos(hdg);
            const double hl = 0.5 * std::max(static_cast<double>(fp.major_size), 1.4) + t.dyn_carve_pad_m;
            const double hw = 0.5 * std::max(static_cast<double>(fp.minor_size), 1.0) + t.dyn_carve_pad_m;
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
                        hits[cidx] *= t.dyn_carve_hits_mult;
                    }
                }
            }
        }
    }

    // Clear previous frame's sparse cell->point reverse list in O(num_active_cells_)
    for (int32_t k = 0; k < num_active_cells_; ++k) {
        cell_pt_head_[active_cells_[k]] = -1;
    }
    num_active_cells_ = 0;

    // Dynamic-First Point Claiming: skip low-Doppler points sitting inside a moving D* OBB
    uint8_t dyn_claimed[RPC_MAX_POINTS]{};
    if (dyn_footprints != nullptr && num_dyn_footprints > 0 && n > 0) {
        for (int32_t fi = 0; fi < num_dyn_footprints; ++fi) {
            const DynamicFootprint& fp = dyn_footprints[fi];
            const double hdg = static_cast<double>(fp.orientation_deg) * kDegToRad;
            const double ux_h = std::sin(hdg);
            const double uy_h = std::cos(hdg);
            const double hl = 0.5 * std::max(static_cast<double>(fp.major_size), 1.4) + t.dyn_claim_pad_m;
            const double hw = 0.5 * std::max(static_cast<double>(fp.minor_size), 1.0) + t.dyn_claim_pad_m;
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

    // 3A. Free-space ray carving pass (executed before hit additions to match Python order)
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

        if (annotations.range_m[i] >= t.ray_carve_min_range_m) {
            for (int f = 0; f < 6; ++f) {
                const int fx = static_cast<int>(std::floor((xr[i] * t.ray_fracs[f] - static_cast<float>(kGridXMin)) * static_cast<float>(kGridInvCellSize)));
                const int fy = static_cast<int>(std::floor((yr[i] * t.ray_fracs[f] - static_cast<float>(kGridYMin)) * static_cast<float>(kGridInvCellSize)));
                if (grid_in_bounds(fy, fx)) {
                    log_odds[fy * RPC_GRID_NX + fx] -= t.ray_carve_delta_lo;
                }
            }
        }
    }

    // 3B. Occupied cell log-odds & running statistics update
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
        const double l_hit = clamp_d(t.hit_lo_base + t.hit_lo_snr_gain * ex, t.hit_lo_min, t.hit_lo_max);
        log_odds[cell] = static_cast<float>(std::min(static_cast<double>(t.log_odds_max), static_cast<double>(log_odds[cell]) + l_hit));
        const double h_prev = static_cast<double>(hits[cell]);
        hits[cell] = static_cast<float>(std::min(t.hits_max, h_prev + 1.0));

        const double wvr = static_cast<double>(annotations.world_vr_mps[i]);
        if (h_prev < 0.5) {
            snr_mean[cell] = static_cast<float>(ex);
            snr_var[cell] = 0.0f;
            micro_dop_sq[cell] = static_cast<float>(wvr * wvr);
        } else {
            const double alpha = t.stat_ema_alpha;
            const double diff = ex - static_cast<double>(snr_mean[cell]);
            snr_mean[cell] = static_cast<float>(static_cast<double>(snr_mean[cell]) + alpha * diff);
            snr_var[cell] = static_cast<float>((1.0 - alpha) * static_cast<double>(snr_var[cell]) + alpha * (diff * diff));
            micro_dop_sq[cell] = static_cast<float>((1.0 - alpha) * static_cast<double>(micro_dop_sq[cell]) + alpha * (wvr * wvr));
        }

        const double wz = static_cast<double>(annotations.z_trust_weight[i]);
        if (wz > t.z_min_weight) {
            z_w_sum[cell] = static_cast<float>(std::min(t.z_w_sum_max, static_cast<double>(z_w_sum[cell]) + wz));
            z_val_sum[cell] = static_cast<float>(static_cast<double>(z_val_sum[cell]) + wz * static_cast<double>(zr_up[i]));
        }
    }

    // 4. Clamp log-odds & assign semantic clutter masks (OVERHEAD_SIGN, FOLIAGE, OBJECT)
    const RpcProfile& p = profile_.raw();
    const double eff_micro_dop_min = std::max(
        static_cast<double>(p.foliage_micro_doppler_min_mps),
        static_cast<double>(p.foliage_micro_doppler_min_mps) + t.foliage_micro_dop_ego_slope * ego_spd_mps
    );

    for (int i = 0; i < RPC_GRID_CELLS; ++i) {
        log_odds[i] = clamp_f(log_odds[i], t.log_odds_min, t.log_odds_max);
        cell_class_[i] = RPC_CLUTTER_NOISE;
        obstacle_cand_mask_[i] = 0;

        if (log_odds[i] < t.occ_log_odds_min || hits[i] < t.occ_hits_min) continue;

        const double zw = static_cast<double>(z_w_sum[i]);
        const double z_mean = static_cast<double>(z_val_sum[i]) / std::max(zw, 1e-5);
        if (zw >= t.overhead_z_w_sum_min && z_mean >= static_cast<double>(p.overhead_z_min_m)) {
            cell_class_[i] = RPC_CLUTTER_OVERHEAD_SIGN;
            continue;
        }

        const double md_rms = std::sqrt(std::max(static_cast<double>(micro_dop_sq[i]), 0.0));
        const bool high_speckle = snr_var[i] >= p.foliage_snr_var_min_db2;
        const bool high_md = md_rms >= eff_micro_dop_min;
        const bool is_foliage =
            ((snr_mean[i] <= p.foliage_excess_snr_max_db) && (high_speckle || high_md)) ||
            ((snr_mean[i] <= t.foliage_alt_snr_max_db) && high_speckle && high_md);

        if (is_foliage) {
            cell_class_[i] = RPC_CLUTTER_FOLIAGE;
        } else {
            cell_class_[i] = RPC_CLUTTER_OBJECT;
            obstacle_cand_mask_[i] = 1;
        }
    }

    // 4B. Stage 2A-2: 5-Class Structural Scene Analysis & Dynamic Road Corridor
    double left_walls[RPC_MAX_STRUCTURES * 2];
    double right_walls[RPC_MAX_STRUCTURES * 2];
    int32_t n_left_walls = 0;
    int32_t n_right_walls = 0;

    structure_analyzer_.analyze(
        obstacle_cand_mask_, log_odds, hits, snr_mean, snr_var,
        cell_class_, ego, ccl_ws_, out_corridor,
        left_walls, n_left_walls, right_walls, n_right_walls
    );

    // 5-7. Static obstacle CCL, guardrail collection, persistent S10001+ & VRU promotion
    static_tracker_.update(
        obstacle_cand_mask_, log_odds, hits, snr_mean, cell_class_,
        out_corridor, SceneStructureAnalyzer::kHardInnerGateM,
        cell_pt_head_, pt_next_, annotations, ego, ego_spd_mps, dt_s,
        ccl_ws_, left_walls, n_left_walls, right_walls, n_right_walls,
        out_static_tracks, out_num_static_tracks, out_promotions, out_num_promotions
    );

    // Update smoothed left/right guardrail lateral lines
    const double ga = t.guardrail_ema_alpha;
    if (n_left_walls > 0) {
        double lw = left_walls[0];
        for (int32_t i = 1; i < n_left_walls; ++i) {
            if (left_walls[i] > lw) lw = left_walls[i];
        }
        left_guardrail_x_ = !is_finite_f(left_guardrail_x_)
                                ? static_cast<float>(lw)
                                : static_cast<float>(ga * lw + (1.0 - ga) * static_cast<double>(left_guardrail_x_));
    }
    if (n_right_walls > 0) {
        double rw = right_walls[0];
        for (int32_t i = 1; i < n_right_walls; ++i) {
            if (right_walls[i] < rw) rw = right_walls[i];
        }
        right_guardrail_x_ = !is_finite_f(right_guardrail_x_)
                                 ? static_cast<float>(rw)
                                 : static_cast<float>(ga * rw + (1.0 - ga) * static_cast<double>(right_guardrail_x_));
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

    // Optional occupancy probability snapshot (skips 19,200 exp() calls on non-snapshot frames)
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
