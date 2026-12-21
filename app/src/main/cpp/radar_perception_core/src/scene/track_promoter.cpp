/**
 * ========================================================================================
 * Stage 2D: Semantic Track Promotion & ADAS Gate Impl (`src/scene/track_promoter.cpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Produces the final single-owner, semantically enriched output track list by combining
 *   dynamic IMM-EKF tracks (D1..), DOGMa static tracks (S10001+), and persistent promoted
 *   scene structures (P20001+: near-road `POLE` and blocking `WALL_BARRIER`).
 *
 * HOW IT WORKS:
 *   1. Enriches confirmed/coasted dynamic tracks with median Z-up, `adas_zone`, and
 *      `class_confidence_pct`.
 *   2. Vetoes static tracks overlapping dynamic OBBs or non-blocking walls/buildings/foliage,
 *      then consolidates multiple fragments inside the same `HARD_GUARD`/`ROAD_OBJECT` 1:1.
 *   3. Classifies surviving static tracks (`POLE`, `PARKED_VEHICLE`, or `STATIC_HAZARD`).
 *   4. Ego-warps & associates promoted structure slots (`hits >= prom_confirm_hits`),
 *      emitting only those that do not overlap any existing dynamic or static track OBB.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/scene/track_promoter.py`
 * TUNING:        `include/tuning_params.hpp -> kTuning.promoter`
 * ========================================================================================
 */

#include "track_promoter.hpp"
#include "tuning_params.hpp"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>

namespace rpc {

namespace {

/** Returns true if point `(px, py)` falls inside the padded oriented bounding box `(ox, oy, o_maj, o_min, o_ori_deg)`. */
bool obb_overlaps(
    double px,
    double py,
    double ox,
    double oy,
    double o_maj,
    double o_min,
    double o_ori_deg,
    double pad
) {
    const double hdg = o_ori_deg * kDegToRad;
    const double ux_h = std::sin(hdg);
    const double uy_h = std::cos(hdg);
    const double dx = px - ox;
    const double dy = py - oy;
    const double hl = 0.5 * std::max(o_maj, 1.0) + pad;
    const double hw = 0.5 * std::max(o_min, 0.8) + pad;
    return (std::fabs(dx * ux_h + dy * uy_h) <= hl) && (std::fabs(dx * uy_h - dy * ux_h) <= hw);
}

/** Converts structure PCA angle (`angle_rad`, CCW from +X) to track heading (`deg`, CW from +Y) and checks OBB overlap. */
bool struct_overlaps(double px, double py, const RpcSceneStructure& s, double pad) {
    double ori = std::fmod(90.0 - static_cast<double>(s.angle_rad) * kRadToDeg, 180.0);
    if (ori < 0.0) ori += 180.0;
    return obb_overlaps(
        px, py,
        static_cast<double>(s.cx_m), static_cast<double>(s.cy_m),
        static_cast<double>(s.l_maj_m), static_cast<double>(s.l_min_m),
        ori, pad
    );
}

/** Looks up curved corridor centerline lateral X (m) at forward range `y_m` (0.0 if corridor is null). */
double center_x_at(double y_m, const RoadCorridorBuf* corridor) {
    if (corridor == nullptr) return 0.0;
    const int idx = clamp_i(static_cast<int>(std::llround(y_m)) - 1, 0, RPC_N_Y_BINS - 1);
    return static_cast<double>(corridor->x_center_m[idx]);
}

/** Maps absolute lateral offset `d_lat` (m) from centerline to `IN_PATH`, `ADJACENT_LANE`, or `OUTER_CONTEXT`. */
int32_t compute_adas_zone(const RpcProfile& prof, double d_lat) {
    if (d_lat <= static_cast<double>(prof.in_path_half_width_m)) return RPC_ADAS_ZONE_IN_PATH;
    if (d_lat <= static_cast<double>(prof.adjacent_lane_half_width_m)) return RPC_ADAS_ZONE_ADJACENT_LANE;
    return RPC_ADAS_ZONE_OUTER_CONTEXT;
}

/** Computes median Z-up elevation (m) from points owned by `tid` whose `z_trust_weight >= z_trust_min`. */
float compute_median_z(
    int32_t tid,
    int32_t n_points,
    const float* zr_up,
    const PointAnnotationsBuf& annotations
) {
    if (n_points <= 0 || zr_up == nullptr) return 0.0f;
    float vals[RPC_MAX_POINTS];
    int32_t cnt = 0;
    for (int32_t i = 0; i < n_points; ++i) {
        if (annotations.assigned_track_id[i] != tid) continue;
        if (annotations.z_trust_weight[i] < kTuning.promoter.z_trust_min) continue;
        const float zv = zr_up[i];
        if (std::isfinite(zv)) {
            vals[cnt++] = zv;
        }
    }
    if (cnt == 0) return 0.0f;
    std::sort(vals, vals + cnt);
    if ((cnt & 1) != 0) return vals[cnt / 2];
    return 0.5f * (vals[cnt / 2 - 1] + vals[cnt / 2]);
}

/** Assigns semantic class (`POLE`, `PARKED_VEHICLE`, or `STATIC_HAZARD`) and confidence % to a static track. */
void classify_static_track(
    const RpcTrackOutput& st,
    const RpcSceneStructure* structs,
    int32_t n_structs,
    double d_lat,
    int32_t& out_cls,
    int32_t& out_conf
) {
    const TrackPromoterTuning& tp = kTuning.promoter;
    const double maj = static_cast<double>(std::max(st.major_size, st.minor_size));
    const double min_s = static_cast<double>(std::min(st.major_size, st.minor_size));

    for (int32_t i = 0; i < n_structs; ++i) {
        const RpcSceneStructure& s = structs[i];
        if (s.label == RPC_STRUCT_POLE_EXEMPT) {
            const double d = std::hypot(static_cast<double>(st.x) - static_cast<double>(s.cx_m),
                                        static_cast<double>(st.y) - static_cast<double>(s.cy_m));
            if (d <= tp.pole_match_dist_m && maj <= tp.pole_max_size_m && st.excess_snr_mean >= tp.pole_min_snr_db) {
                out_cls = RPC_CLASS_POLE;
                out_conf = std::min<int32_t>(95, 65 + st.hits * 4);
                return;
            }
        }
    }

    if (maj >= tp.parked_min_maj_m && maj <= tp.parked_max_maj_m &&
        min_s >= tp.parked_min_min_m && (maj * min_s >= tp.parked_min_area_m2) &&
        st.excess_snr_mean >= tp.parked_min_snr_db) {
        const int32_t bonus = (d_lat <= 2.2) ? 10 : 0;
        out_cls = RPC_CLASS_PARKED_VEHICLE;
        out_conf = std::min<int32_t>(96, 72 + std::min<int32_t>(24, st.hits * 3 + bonus));
        return;
    }

    for (int32_t i = 0; i < n_structs; ++i) {
        const RpcSceneStructure& s = structs[i];
        if (s.label == RPC_STRUCT_HARD_GUARD) {
            const double d = std::hypot(static_cast<double>(st.x) - static_cast<double>(s.cx_m),
                                        static_cast<double>(st.y) - static_cast<double>(s.cy_m));
            if (d <= tp.hard_guard_cls_dist_m) {
                out_cls = RPC_CLASS_STATIC_HAZARD;
                out_conf = std::min<int32_t>(92, 65 + st.hits * 4);
                return;
            }
        }
    }

    out_cls = RPC_CLASS_STATIC_HAZARD;
    out_conf = std::min<int32_t>(88, 55 + st.hits * 4);
}

}  // namespace

/** Clears all persistent promoted structure slots and resets ID counter to `RPC_PROMOTED_TID_START` (20001). */
void TrackPromoter::reset() {
    num_slots_ = 0;
    next_promoted_tid_ = RPC_PROMOTED_TID_START;
}

/**
 * Executes Stage 2D enrichment, vetoing, 1:1 consolidation, and P20001+ promotion.
 * Writes the final non-overlapping track list into `out_tracks[0..out_num_tracks-1]`.
 */
void TrackPromoter::apply(
    const RpcProfile& prof,
    const RpcTrackOutput* dyn_tracks,
    int32_t n_dyn,
    const RpcTrackOutput* stat_tracks,
    int32_t n_stat,
    const RoadCorridorBuf* corridor,
    int32_t n_points,
    const float* zr_up,
    const PointAnnotationsBuf& annotations,
    const RpcEgoState& ego,
    RpcTrackOutput* out_tracks,
    int32_t out_cap,
    int32_t& out_num_tracks
) {
    const TrackPromoterTuning& tp = kTuning.promoter;
    out_num_tracks = 0;
    if (out_tracks == nullptr || out_cap <= 0) return;

    const RpcSceneStructure* structs = (corridor != nullptr) ? corridor->structures : nullptr;
    const int32_t n_structs = (corridor != nullptr) ? corridor->num_structures : 0;

    // 1. Enrich Confirmed/Coasted Dynamic Tracks (D1..9999)
    int32_t n_edyn = 0;
    for (int32_t i = 0; i < n_dyn && n_edyn < RPC_MAX_DYNAMIC_TRACKS; ++i) {
        RpcTrackOutput d = dyn_tracks[i];
        if (d.state != RPC_TRACK_STATE_CONFIRMED && d.state != RPC_TRACK_STATE_COASTED) continue;
        const double d_lat = std::fabs(static_cast<double>(d.x) - center_x_at(static_cast<double>(d.y), corridor));
        d.z = compute_median_z(d.tid, n_points, zr_up, annotations);
        d.semantic_source = RPC_SEMANTIC_SOURCE_DYNAMIC_EKF;
        d.adas_zone = compute_adas_zone(prof, d_lat);
        const int32_t raw_cc = (d.class_hint == RPC_CLASS_VEHICLE || d.class_hint == RPC_CLASS_VRU)
                                   ? d.confidence_pct
                                   : std::max<int32_t>(40, d.confidence_pct - 15);
        d.class_confidence_pct = clamp_i(raw_cc, 0, 100);
        enriched_dyn_[n_edyn++] = d;
    }

    // 2. Filter Static Tracks (S10001+): D* overlap + DOGMa Wall/Building/Foliage veto
    int32_t n_cand = 0;
    for (int32_t i = 0; i < n_stat && n_cand < RPC_MAX_STATIC_TRACKS; ++i) {
        const RpcTrackOutput& st = stat_tracks[i];
        if (st.state != RPC_TRACK_STATE_CONFIRMED && st.state != RPC_TRACK_STATE_COASTED) continue;

        bool ov_dyn = false;
        for (int32_t j = 0; j < n_edyn; ++j) {
            const RpcTrackOutput& d = enriched_dyn_[j];
            if (obb_overlaps(st.x, st.y, d.x, d.y, d.major_size, d.minor_size, d.orientation_deg, tp.dyn_obb_veto_pad_m)) {
                ov_dyn = true;
                break;
            }
        }
        if (ov_dyn) continue;

        bool in_hard_guard = false;
        bool in_veto = false;
        for (int32_t si = 0; si < n_structs; ++si) {
            const RpcSceneStructure& s = structs[si];
            if (s.label == RPC_STRUCT_HARD_GUARD && struct_overlaps(st.x, st.y, s, tp.hard_guard_match_pad_m)) {
                in_hard_guard = true;
                break;
            }
            if ((s.label == RPC_STRUCT_FOLIAGE_CURB ||
                 ((s.label == RPC_STRUCT_WALL || s.label == RPC_STRUCT_BUILDING) &&
                  s.min_d_center_m > prof.wall_promote_max_d_center_m)) &&
                struct_overlaps(st.x, st.y, s, tp.veto_struct_pad_m)) {
                in_veto = true;
            }
        }
        if (!in_hard_guard && in_veto) continue;
        cand_stat_[n_cand++] = st;
    }

    // Consolidate multiple S* fragments inside the same HARD_GUARD / ROAD_OBJECT 1:1
    int32_t order[RPC_MAX_STATIC_TRACKS];
    for (int32_t i = 0; i < n_cand; ++i) order[i] = i;
    std::sort(order, order + n_cand, [&](int32_t a, int32_t b) {
        if (cand_stat_[a].hits != cand_stat_[b].hits) return cand_stat_[a].hits > cand_stat_[b].hits;
        return cand_stat_[a].tid < cand_stat_[b].tid;
    });

    uint8_t struct_claimed[RPC_MAX_STRUCTURES]{};
    int32_t n_cons = 0;
    for (int32_t oi = 0; oi < n_cand; ++oi) {
        RpcTrackOutput st = cand_stat_[order[oi]];
        int32_t matched_si = -1;
        for (int32_t si = 0; si < n_structs; ++si) {
            const RpcSceneStructure& s = structs[si];
            if ((s.label == RPC_STRUCT_HARD_GUARD || s.label == RPC_STRUCT_ROAD_OBJECT) &&
                struct_overlaps(st.x, st.y, s, tp.guard_consolidate_pad_m)) {
                matched_si = si;
                break;
            }
        }
        if (matched_si >= 0) {
            if (struct_claimed[matched_si] != 0) continue;
            struct_claimed[matched_si] = 1;
            const RpcSceneStructure& gs = structs[matched_si];
            if (gs.l_maj_m > st.major_size || gs.l_min_m > st.minor_size) {
                st.x = gs.cx_m;
                st.y = gs.cy_m;
                st.major_size = std::max(st.major_size, gs.l_maj_m);
                st.minor_size = std::max(st.minor_size, gs.l_min_m);
                double ori = std::fmod(90.0 - static_cast<double>(gs.angle_rad) * kRadToDeg, 180.0);
                if (ori < 0.0) ori += 180.0;
                st.orientation_deg = static_cast<float>(ori);
            }
        }
        consolidated_stat_[n_cons++] = st;
    }

    int32_t n_estat = 0;
    for (int32_t i = 0; i < n_cons; ++i) {
        RpcTrackOutput st = consolidated_stat_[i];
        const double d_lat = std::fabs(static_cast<double>(st.x) - center_x_at(static_cast<double>(st.y), corridor));
        int32_t cls_id = RPC_CLASS_STATIC_HAZARD;
        int32_t c_conf = 60;
        classify_static_track(st, structs, n_structs, d_lat, cls_id, c_conf);
        st.class_hint = cls_id;
        st.z = compute_median_z(st.tid, n_points, zr_up, annotations);
        st.semantic_source = RPC_SEMANTIC_SOURCE_DOGMA_STATIC;
        st.adas_zone = compute_adas_zone(prof, d_lat);
        st.class_confidence_pct = clamp_i(c_conf, 0, 100);
        enriched_stat_[n_estat++] = st;
    }

    // 3. Collect promotable SceneStructure candidates (POLE <= 3.5m, WALL/BLDG <= 2.2m)
    struct PromCand {
        int32_t cls_id;
        double cx, cy, maj, min_s, ori;
    };
    PromCand cands[RPC_MAX_STRUCTURES];
    int32_t n_prom_cands = 0;

    auto overlaps_existing = [&](double px, double py, double pad) -> bool {
        for (int32_t i = 0; i < n_edyn; ++i) {
            const RpcTrackOutput& t = enriched_dyn_[i];
            if (obb_overlaps(px, py, t.x, t.y, t.major_size, t.minor_size, t.orientation_deg, pad)) return true;
        }
        for (int32_t i = 0; i < n_estat; ++i) {
            const RpcTrackOutput& t = enriched_stat_[i];
            if (obb_overlaps(px, py, t.x, t.y, t.major_size, t.minor_size, t.orientation_deg, pad)) return true;
        }
        return false;
    };

    for (int32_t si = 0; si < n_structs && n_prom_cands < RPC_MAX_STRUCTURES; ++si) {
        const RpcSceneStructure& s = structs[si];
        if (s.cy_m < tp.prom_min_cy_m || s.cy_m > tp.prom_max_cy_m) continue;

        int32_t target_cls = -1;
        if (s.label == RPC_STRUCT_POLE_EXEMPT) {
            if (s.min_d_center_m <= prof.pole_promote_max_d_center_m) target_cls = RPC_CLASS_POLE;
        } else if (s.label == RPC_STRUCT_WALL || s.label == RPC_STRUCT_BUILDING) {
            if (s.min_d_center_m <= prof.wall_promote_max_d_center_m) target_cls = RPC_CLASS_WALL_BARRIER;
        }
        if (target_cls < 0) continue;
        if (overlaps_existing(static_cast<double>(s.cx_m), static_cast<double>(s.cy_m), tp.prom_owner_pad_m)) continue;

        double ori = std::fmod(90.0 - static_cast<double>(s.angle_rad) * kRadToDeg, 180.0);
        if (ori < 0.0) ori += 180.0;
        cands[n_prom_cands++] = PromCand{
            target_cls,
            static_cast<double>(s.cx_m),
            static_cast<double>(s.cy_m),
            std::max(0.8, static_cast<double>(s.l_maj_m)),
            std::max(0.7, static_cast<double>(s.l_min_m)),
            ori
        };
    }

    // 4. Ego-warp & associate promoted slots (requires hits >= 4)
    if (ego.is_standstill == 0) {
        const double c_y = std::cos(static_cast<double>(ego.delta_yaw_rad));
        const double s_y = std::sin(static_cast<double>(ego.delta_yaw_rad));
        const double dyaw_deg = static_cast<double>(ego.delta_yaw_rad) * kRadToDeg;
        for (int32_t i = 0; i < num_slots_; ++i) {
            PromotedSlot& sl = slots_[i];
            const double tx = sl.x - static_cast<double>(ego.delta_x_m);
            const double ty = sl.y - static_cast<double>(ego.delta_y_m);
            sl.x = c_y * tx + s_y * ty;
            sl.y = -s_y * tx + c_y * ty;
            sl.orientation_deg = std::fmod(sl.orientation_deg + dyaw_deg, 180.0);
            if (sl.orientation_deg < 0.0) sl.orientation_deg += 180.0;
        }
    }

    uint8_t matched_c[RPC_MAX_STRUCTURES]{};
    PromotedSlot surviving[RPC_MAX_STRUCTURES];
    int32_t n_surv = 0;

    for (int32_t i = 0; i < num_slots_; ++i) {
        PromotedSlot sl = slots_[i];
        int32_t best_j = -1;
        double best_d = (sl.class_hint == RPC_CLASS_POLE) ? tp.prom_assoc_pole_dist_m : tp.prom_assoc_wall_dist_m;
        for (int32_t j = 0; j < n_prom_cands; ++j) {
            if (matched_c[j] != 0 || cands[j].cls_id != sl.class_hint) continue;
            const double d = std::hypot(sl.x - cands[j].cx, sl.y - cands[j].cy);
            if (d < best_d) {
                best_d = d;
                best_j = j;
            }
        }
        if (best_j >= 0) {
            matched_c[best_j] = 1;
            const PromCand& c = cands[best_j];
            sl.x = tp.prom_pos_ema_alpha * c.cx + (1.0 - tp.prom_pos_ema_alpha) * sl.x;
            sl.y = tp.prom_pos_ema_alpha * c.cy + (1.0 - tp.prom_pos_ema_alpha) * sl.y;
            sl.major_size = tp.prom_size_ema_alpha * c.maj + (1.0 - tp.prom_size_ema_alpha) * sl.major_size;
            sl.minor_size = tp.prom_size_ema_alpha * c.min_s + (1.0 - tp.prom_size_ema_alpha) * sl.minor_size;
            sl.orientation_deg = c.ori;
            ++sl.hits;
            ++sl.age;
            sl.misses = 0;
            if (n_surv < RPC_MAX_STRUCTURES) surviving[n_surv++] = sl;
        } else {
            ++sl.misses;
            ++sl.age;
            const int32_t max_miss = (sl.hits >= tp.prom_confirm_hits) ? tp.prom_max_miss_confirmed : tp.prom_max_miss_tentative;
            if (sl.misses <= max_miss &&
                sl.y >= tp.prom_survive_min_y_m &&
                sl.y <= tp.prom_survive_max_y_m &&
                std::fabs(sl.x) <= tp.prom_survive_max_abs_x_m) {
                if (n_surv < RPC_MAX_STRUCTURES) surviving[n_surv++] = sl;
            }
        }
    }

    for (int32_t j = 0; j < n_prom_cands && n_surv < RPC_MAX_STRUCTURES; ++j) {
        if (matched_c[j] != 0) continue;
        const PromCand& c = cands[j];
        surviving[n_surv++] = PromotedSlot{
            next_promoted_tid_++, c.cls_id, c.cx, c.cy, c.maj, c.min_s, c.ori, 1, 0, 1
        };
    }

    num_slots_ = n_surv;
    for (int32_t i = 0; i < n_surv; ++i) slots_[i] = surviving[i];

    // 5. Assemble final non-overlapping track list
    for (int32_t i = 0; i < n_edyn && out_num_tracks < out_cap; ++i) {
        out_tracks[out_num_tracks++] = enriched_dyn_[i];
    }
    for (int32_t i = 0; i < n_estat && out_num_tracks < out_cap; ++i) {
        out_tracks[out_num_tracks++] = enriched_stat_[i];
    }

    const int32_t base_count = out_num_tracks;
    for (int32_t i = 0; i < num_slots_ && out_num_tracks < out_cap; ++i) {
        const PromotedSlot& sl = slots_[i];
        if (sl.hits < tp.prom_confirm_hits) continue;

        bool ov = false;
        for (int32_t k = 0; k < out_num_tracks; ++k) {
            const RpcTrackOutput& t = out_tracks[k];
            if (obb_overlaps(sl.x, sl.y, t.x, t.y, t.major_size, t.minor_size, t.orientation_deg, tp.prom_emit_overlap_pad_m)) {
                ov = true;
                break;
            }
        }
        (void)base_count;
        if (ov) continue;

        const double d_lat = std::fabs(sl.x - center_x_at(sl.y, corridor));
        const int32_t state = (sl.misses == 0) ? RPC_TRACK_STATE_CONFIRMED : RPC_TRACK_STATE_COASTED;
        const int32_t conf = clamp_i(48 + sl.hits * 8 - sl.misses * 10, 45, 98);
        const int32_t c_conf = (sl.class_hint == RPC_CLASS_POLE)
                                   ? std::min<int32_t>(96, 62 + sl.hits * 5)
                                   : std::min<int32_t>(95, 68 + sl.hits * 4);

        RpcTrackOutput pt{};
        pt.tid = sl.tid;
        pt.x = static_cast<float>(sl.x);
        pt.y = static_cast<float>(sl.y);
        pt.vx = -ego.vx_right_mps;
        pt.vy = -ego.vy_fwd_mps;
        pt.ax = 0.0f;
        pt.ay = 0.0f;
        pt.major_size = static_cast<float>(sl.major_size);
        pt.minor_size = static_cast<float>(sl.minor_size);
        pt.orientation_deg = static_cast<float>(sl.orientation_deg);
        pt.state = state;
        pt.is_stationary = 1;
        pt.existence_prob = static_cast<float>(std::min(0.99, 0.55 + 0.08 * sl.hits));
        pt.confidence_pct = conf;
        pt.num_points = 0;
        pt.excess_snr_mean = 0.0f;
        pt.class_hint = sl.class_hint;
        pt.age_frames = sl.age;
        pt.hits = sl.hits;
        pt.misses = sl.misses;
        pt.z = 0.0f;
        pt.semantic_source = RPC_SEMANTIC_SOURCE_SCENE_PROMOTED;
        pt.adas_zone = compute_adas_zone(prof, d_lat);
        pt.class_confidence_pct = c_conf;
        out_tracks[out_num_tracks++] = pt;
    }
}

}  // namespace rpc
