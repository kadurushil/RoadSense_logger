/**
 * ========================================================================================
 * Stage 2B-3: DOGMa Static-vs-Dynamic Arbitration Impl (`src/tracking/static_arbitration.cpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Decides whether a dynamic track birth or active dynamic track overlaps a known static
 *   structure (wall, building, pole, foliage, parked obstacle, or DOGMa occupied cell) so
 *   stationary clutter never spawns phantom moving D1.. tracks.
 *
 * HOW IT WORKS:
 *   - `classify_static_overlap()`: returns overlap severity level:
 *       * `0` = open drivable road
 *       * `1` = road boundary / mature occupied cell / `HARD_GUARD` / `ROAD_OBJECT` / S10001+
 *       * `2` = `BEYOND_STRUCTURE` / guardrail / building / foliage / overhead / `POLE_EXEMPT`
 *   - `allow_dynamic_birth_on_static()`: enforces stricter cluster size, Doppler, and SNR
 *     requirements before spawning a new dynamic track at level 1 or 2.
 *   - `should_prune_by_static_dominance()`: prunes low-speed or stalled dynamic tracks that
 *     remain trapped on static structures (Stage 6B).
 *
 * PYTHON MIRROR: `tools/radar_perception_core/tracking/static_arbitration.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.gtrack (arb_* fields)`
 * ========================================================================================
 */

#include "static_arbitration.hpp"
#include "tuning_params.hpp"
#include "../grid/grid_constants.hpp"

#include <algorithm>
#include <cmath>

namespace rpc {

/**
 * Checks `(px, py)` against BEV `zone_grid`, DOGMa cell classes/occupancy, oriented scene
 * structure boxes, and confirmed static `S10001+` tracks. Returns `0` (clear), `1` (soft), or `2` (hard).
 */
int32_t classify_static_overlap(
    double px,
    double py,
    const RoadCorridorBuf* road_corridor,
    const RpcTrackOutput* static_tracks,
    int32_t num_static_tracks,
    const float* occ_log_odds,
    const float* occ_hits,
    const uint8_t* occ_cell_class
) {
    const GtrackTuning& t = kTuning.gtrack;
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
                if (occ_log_odds[cidx] >= t.arb_occ_lo_min && occ_hits[cidx] >= t.arb_occ_hits_min) {
                    level = std::max(level, 1);
                }
            }
        }

        for (int32_t i = 0; i < road_corridor->num_structures; ++i) {
            const RpcSceneStructure& s = road_corridor->structures[i];
            const double dx = px - static_cast<double>(s.cx_m);
            const double dy = py - static_cast<double>(s.cy_m);
            if (s.label == RPC_STRUCT_POLE_EXEMPT) {
                if ((dx * dx + dy * dy) <= (t.arb_pole_radius_m * t.arb_pole_radius_m)) {
                    return 2;
                }
            } else if (s.label == RPC_STRUCT_WALL ||
                       s.label == RPC_STRUCT_BUILDING ||
                       s.label == RPC_STRUCT_FOLIAGE_CURB) {
                const double ca = std::cos(static_cast<double>(s.angle_rad));
                const double sa = std::sin(static_cast<double>(s.angle_rad));
                const double u = std::fabs(dx * ca + dy * sa);
                const double v = std::fabs(-dx * sa + dy * ca);
                if (u <= (0.5 * static_cast<double>(s.l_maj_m) + t.arb_struct_pad_m) &&
                    v <= (0.5 * static_cast<double>(s.l_min_m) + t.arb_struct_pad_m)) {
                    return 2;
                }
            } else if (s.label == RPC_STRUCT_HARD_GUARD || s.label == RPC_STRUCT_ROAD_OBJECT) {
                const double ca = std::cos(static_cast<double>(s.angle_rad));
                const double sa = std::sin(static_cast<double>(s.angle_rad));
                const double u = std::fabs(dx * ca + dy * sa);
                const double v = std::fabs(-dx * sa + dy * ca);
                if (u <= (0.5 * static_cast<double>(s.l_maj_m) + t.arb_road_obj_pad_m) &&
                    v <= (0.5 * static_cast<double>(s.l_min_m) + t.arb_road_obj_pad_m)) {
                    level = std::max(level, 1);
                }
            }
        }
    }

    if (static_tracks != nullptr && num_static_tracks > 0) {
        for (int32_t i = 0; i < num_static_tracks; ++i) {
            const RpcTrackOutput& st = static_tracks[i];
            if (st.hits < t.arb_static_min_hits) continue;
            const double r_s = std::max(0.5 * static_cast<double>(st.major_size), t.arb_static_min_half_maj_m) +
                               t.arb_road_obj_pad_m;
            if (std::hypot(px - static_cast<double>(st.x), py - static_cast<double>(st.y)) <= r_s) {
                level = std::max(level, 1);
                break;
            }
        }
    }
    return level;
}

/** Birth gate: returns false if a candidate DBSCAN cluster lacks sufficient evidence for its `overlap_level`. */
bool allow_dynamic_birth_on_static(
    int32_t overlap_level,
    int32_t cluster_size,
    double mean_wvr,
    double excess_snr_db
) {
    const GtrackTuning& t = kTuning.gtrack;
    if (overlap_level == 2) {
        return cluster_size >= t.arb_birth_ov2_min_pts &&
               std::fabs(mean_wvr) >= t.arb_birth_ov2_min_wvr_mps &&
               excess_snr_db >= t.arb_birth_ov2_min_snr_db;
    }
    if (overlap_level == 1) {
        return cluster_size >= t.arb_birth_ov1_min_pts &&
               std::fabs(mean_wvr) >= t.arb_birth_ov1_min_wvr_mps;
    }
    return true;
}

/** Stage 6B pruner: returns true if an active dynamic track is stalled/slow atop a level 1 or 2 static owner. */
bool should_prune_by_static_dominance(
    int32_t overlap_level,
    double world_spd,
    int32_t hits,
    int32_t age,
    double max_world_disp_m,
    bool is_promoted_crossing
) {
    const GtrackTuning& t = kTuning.gtrack;
    if (overlap_level == 2) {
        return world_spd < t.arb_prune_ov2_min_spd_mps ||
               (hits <= t.arb_prune_ov2_early_hits && world_spd < t.arb_prune_ov2_early_spd_mps) ||
               is_promoted_crossing ||
               (age >= t.arb_prune_ov2_stall_age && max_world_disp_m < t.arb_prune_ov2_stall_disp_m);
    }
    if (overlap_level == 1) {
        if (is_promoted_crossing) {
            return world_spd < t.arb_prune_ov1_promo_spd_mps && hits >= t.arb_prune_ov1_promo_hits;
        }
        return world_spd < t.arb_prune_ov1_min_spd_mps ||
               (hits <= t.arb_prune_ov1_early_hits && world_spd < t.arb_prune_ov1_early_spd_mps) ||
               (age >= t.arb_prune_ov1_stall_age && max_world_disp_m < t.arb_prune_ov1_stall_disp_m);
    }
    return false;
}

}  // namespace rpc
