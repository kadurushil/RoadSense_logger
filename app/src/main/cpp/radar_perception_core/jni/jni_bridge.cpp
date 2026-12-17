#include <jni.h>
#include <android/log.h>

#include "rpc_api.h"
#include "rpc_types.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>

#define RPC_LOG_TAG "RadarPerceptionJNI"
#define RPC_LOGI(...) __android_log_print(ANDROID_LOG_INFO, RPC_LOG_TAG, __VA_ARGS__)
#define RPC_LOGE(...) __android_log_print(ANDROID_LOG_ERROR, RPC_LOG_TAG, __VA_ARGS__)

namespace {

constexpr int32_t kTrackStrideFloats = 14;
constexpr int32_t kStructStrideFloats = 10;
constexpr int32_t kCellStrideFloats = 4;   // (x_m, y_m, class_id, occ_prob)
constexpr int32_t kMetaLen = 15;

// Thread-local or engine-associated scratch avoids stack overflow on Android threads (1 MB stack)
struct JniEngineBox {
    RpcEngineHandle* handle = nullptr;
    RpcTrackOutput tracks[RPC_MAX_TRACKS];
    RpcSceneStructure structs[RPC_MAX_STRUCTURES];
    float y_bins[RPC_N_Y_BINS];
    float x_center[RPC_N_Y_BINS];
    float x_left[RPC_N_Y_BINS];
    float x_right[RPC_N_Y_BINS];
    uint8_t left_solid[RPC_N_Y_BINS];
    uint8_t right_solid[RPC_N_Y_BINS];
    float occ_prob[RPC_GRID_CELLS];
    uint8_t cell_class[RPC_GRID_CELLS];
    float drivable_len_smooth = 30.0f;
};

void unpack_profile_array(const jfloat* arr, jsize len, RpcProfile& prof) {
    rpc_profile_init_default(&prof);
    if (arr == nullptr || len < 30) return;

    prof.sigma_r_m = arr[0];
    prof.sigma_theta_deg_boresight = arr[1];
    prof.sigma_vr_mps_floor = arr[2];
    prof.static_doppler_floor_mps = arr[3];
    prof.moving_world_vr_static_gate_mps = arr[4];
    prof.sigma_z0_m = arr[5];
    prof.sigma_z_per_meter_range = arr[6];
    prof.z_reliable_max_range_m = arr[7];
    prof.overhead_z_min_m = arr[8];
    prof.ground_z_max_m = arr[9];
    prof.cfar_snr_ref_db = arr[10];
    prof.cfar_snr_slope_db_per_dec = arr[11];
    prof.foliage_excess_snr_max_db = arr[12];
    prof.foliage_snr_var_min_db2 = arr[13];
    prof.foliage_micro_doppler_min_mps = arr[14];
    prof.sidelobe_dr_m = arr[15];
    prof.sidelobe_dvr_mps = arr[16];
    prof.sidelobe_min_daz_deg = arr[17];
    prof.sidelobe_min_dsnr_db = arr[18];
    prof.double_bounce_dr_m = arr[19];
    prof.double_bounce_dvr_mps = arr[20];
    prof.double_bounce_max_daz_deg = arr[21];
    prof.double_bounce_min_dsnr_db = arr[22];
    prof.wake_behind_min_m = arr[23];
    prof.wake_behind_max_m = arr[24];
    prof.wake_max_daz_deg = arr[25];
    prof.wake_min_dsnr_db = arr[26];
    prof.mount_x_right_m = arr[27];
    prof.mount_y_fwd_m = arr[28];
    prof.z_sign = arr[29];

    if (len >= 31) {
        const int32_t lut_len = std::min<int32_t>(static_cast<int32_t>(arr[30]), RPC_AZ_LUT_MAX);
        if (lut_len > 0 && len >= 31 + 2 * lut_len) {
            prof.lut_len = lut_len;
            for (int32_t i = 0; i < lut_len; ++i) {
                prof.azimuth_grid_deg[i] = arr[31 + i];
                prof.two_way_gain_lut_db[i] = arr[31 + lut_len + i];
            }
        }
    }
}

}  // namespace

extern "C" {

JNIEXPORT jint JNICALL
Java_com_bajajauto_roadsense_perception_RadarPerceptionNative_nativeApiVersion(
    JNIEnv* /*env*/,
    jclass /*clazz*/
) {
    return rpc_api_version();
}

JNIEXPORT jlong JNICALL
Java_com_bajajauto_roadsense_perception_RadarPerceptionNative_nativeCreate(
    JNIEnv* env,
    jclass /*clazz*/,
    jfloatArray profile_floats
) {
    RpcProfile prof{};
    rpc_profile_init_default(&prof);
    if (profile_floats != nullptr) {
        const jsize len = env->GetArrayLength(profile_floats);
        jfloat* elems = env->GetFloatArrayElements(profile_floats, nullptr);
        if (elems != nullptr) {
            unpack_profile_array(elems, len, prof);
            env->ReleaseFloatArrayElements(profile_floats, elems, JNI_ABORT);
        }
    }

    auto* box = new (std::nothrow) JniEngineBox();
    if (box == nullptr) return 0L;
    box->handle = rpc_engine_create(&prof);
    if (box->handle == nullptr) {
        delete box;
        RPC_LOGE("rpc_engine_create returned NULL");
        return 0L;
    }
    RPC_LOGI("Created shared C++17 RadarPerceptionEngine (ABI %d, z_sign=%.1f)", rpc_api_version(), prof.z_sign);
    return reinterpret_cast<jlong>(box);
}

JNIEXPORT void JNICALL
Java_com_bajajauto_roadsense_perception_RadarPerceptionNative_nativeReset(
    JNIEnv* /*env*/,
    jclass /*clazz*/,
    jlong handle_ptr
) {
    auto* box = reinterpret_cast<JniEngineBox*>(handle_ptr);
    if (box != nullptr && box->handle != nullptr) {
        rpc_engine_reset(box->handle);
        box->drivable_len_smooth = 30.0f;
    }
}

JNIEXPORT void JNICALL
Java_com_bajajauto_roadsense_perception_RadarPerceptionNative_nativeDestroy(
    JNIEnv* /*env*/,
    jclass /*clazz*/,
    jlong handle_ptr
) {
    auto* box = reinterpret_cast<JniEngineBox*>(handle_ptr);
    if (box != nullptr) {
        if (box->handle != nullptr) {
            rpc_engine_destroy(box->handle);
            box->handle = nullptr;
        }
        delete box;
    }
}

/**
 * Zero-GC JNI frame execution.
 *
 * Writes:
 *   out_tracks_flat : [numTracks * 14] floats per track:
 *                     (tid, x, y, vx, vy, major, minor, oriDeg, state, isStat, confPct, numPts, exSnr, classHint)
 *   out_cells_flat  : [numCells * 4] floats per occupied DOGMa cell (occ_prob >= 0.55):
 *                     (cell_x_m, cell_y_m, cell_class, occ_prob)
 *   out_corridor_flat: [RPC_N_Y_BINS * 3] floats: x_center[60], x_left[60], x_right[60]
 *   out_meta_flat   : [10] floats:
 *                     [0]=numTracks, [1]=numCells, [2]=procTimeUs, [3]=egoVx, [4]=egoVy,
 *                     [5]=egoYawRate, [6]=isStandstill, [7]=sourceTier, [8]=leftWallMean, [9]=rightWallMean
 */
JNIEXPORT jint JNICALL
Java_com_bajajauto_roadsense_perception_RadarPerceptionNative_nativeProcessFrame(
    JNIEnv* env,
    jclass /*clazz*/,
    jlong handle_ptr,
    jint num_points,
    jfloatArray in_x,
    jfloatArray in_y,
    jfloatArray in_z,
    jfloatArray in_vr,
    jfloatArray in_snr,
    jfloat dt_s,
    jint can_valid,
    jfloat can_speed_mps,
    jfloat can_yaw_radps,
    jint can_imu_stuck,
    jfloat phone_yaw_radps,
    jfloat phone_gyro_norm_radps,
    jfloat gnss_speed_mps,
    jfloat wheel_speed_mps,
    jboolean want_dogma_cells,
    jfloatArray out_tracks_flat,
    jint max_tracks,
    jfloatArray out_structs_flat,
    jint max_structs,
    jfloatArray out_cells_flat,
    jint max_cells,
    jfloatArray out_corridor_flat,
    jfloatArray out_meta_flat
) {
    auto* box = reinterpret_cast<JniEngineBox*>(handle_ptr);
    if (box == nullptr || box->handle == nullptr) return -1;

    const int32_t n = std::max<int32_t>(0, std::min<int32_t>(num_points, RPC_MAX_POINTS));

    float local_x[RPC_MAX_POINTS];
    float local_y[RPC_MAX_POINTS];
    float local_z[RPC_MAX_POINTS];
    float local_vr[RPC_MAX_POINTS];
    float local_snr[RPC_MAX_POINTS];

    if (n > 0) {
        env->GetFloatArrayRegion(in_x, 0, n, local_x);
        env->GetFloatArrayRegion(in_y, 0, n, local_y);
        env->GetFloatArrayRegion(in_z, 0, n, local_z);
        env->GetFloatArrayRegion(in_vr, 0, n, local_vr);
        env->GetFloatArrayRegion(in_snr, 0, n, local_snr);
    }

    RpcEgoHint hint{};
    hint.can_valid = can_valid;
    hint.can_speed_mps = can_speed_mps;
    hint.can_yaw_rate_radps = can_yaw_radps;
    hint.can_imu_stuck = can_imu_stuck;
    hint.phone_yaw_rate_radps = phone_yaw_radps;
    hint.phone_gyro_norm_radps = phone_gyro_norm_radps;
    hint.gnss_speed_mps = gnss_speed_mps;
    hint.wheel_speed_mps = wheel_speed_mps;

    RpcFrameOutput out{};
    out.out_tracks = box->tracks;
    out.tracks_capacity = RPC_MAX_TRACKS;
    out.out_structures = box->structs;
    out.structures_capacity = RPC_MAX_STRUCTURES;
    out.out_y_bins_m = box->y_bins;
    out.out_x_center_m = box->x_center;
    out.out_x_left_wall_m = box->x_left;
    out.out_x_right_wall_m = box->x_right;
    out.out_left_solid_mask = box->left_solid;
    out.out_right_solid_mask = box->right_solid;
    out.build_grid_snapshot = (want_dogma_cells == JNI_TRUE) ? 1 : 0;
    out.out_occ_prob = (want_dogma_cells == JNI_TRUE) ? box->occ_prob : nullptr;
    out.out_cell_class = (want_dogma_cells == JNI_TRUE) ? box->cell_class : nullptr;

    const int32_t rc = rpc_engine_process_frame(
        box->handle, n, local_x, local_y, local_z, local_vr, local_snr, dt_s, &hint, &out
    );
    if (rc != 0) return rc;

    // Pack tracks
    const int32_t n_tr = std::min<int32_t>(out.num_tracks, std::max<int32_t>(0, max_tracks));
    if (n_tr > 0 && out_tracks_flat != nullptr) {
        float packed_tr[RPC_MAX_TRACKS * kTrackStrideFloats];
        for (int32_t i = 0; i < n_tr; ++i) {
            const RpcTrackOutput& t = box->tracks[i];
            float* dst = packed_tr + i * kTrackStrideFloats;
            dst[0] = static_cast<float>(t.tid);
            dst[1] = t.x;
            dst[2] = t.y;
            dst[3] = t.vx;
            dst[4] = t.vy;
            dst[5] = t.major_size;
            dst[6] = t.minor_size;
            dst[7] = t.orientation_deg;
            dst[8] = static_cast<float>(t.state);
            dst[9] = static_cast<float>(t.is_stationary);
            dst[10] = static_cast<float>(t.confidence_pct);
            dst[11] = static_cast<float>(t.num_points);
            dst[12] = t.excess_snr_mean;
            dst[13] = static_cast<float>(t.class_hint);
        }
        env->SetFloatArrayRegion(out_tracks_flat, 0, n_tr * kTrackStrideFloats, packed_tr);
    }

    // Pack scene structures (for RCPC v1 live sidecar logging)
    const int32_t n_st = std::min<int32_t>(out.num_structures, std::max<int32_t>(0, max_structs));
    if (n_st > 0 && out_structs_flat != nullptr) {
        float packed_st[RPC_MAX_STRUCTURES * kStructStrideFloats];
        for (int32_t i = 0; i < n_st; ++i) {
            const RpcSceneStructure& s = box->structs[i];
            float* dst = packed_st + i * kStructStrideFloats;
            dst[0] = static_cast<float>(s.label);
            dst[1] = static_cast<float>(s.sid_num);
            dst[2] = s.cx_m;
            dst[3] = s.cy_m;
            dst[4] = s.l_maj_m;
            dst[5] = s.l_min_m;
            dst[6] = s.angle_rad;
            dst[7] = s.area_m2;
            dst[8] = s.eig_ratio;
            dst[9] = s.min_d_center_m;
        }
        env->SetFloatArrayRegion(out_structs_flat, 0, n_st * kStructStrideFloats, packed_st);
    }

    // Pack sparse occupied DOGMa cells (occ_prob >= 0.55) when requested
    int32_t n_cells = 0;
    if (want_dogma_cells == JNI_TRUE && out_cells_flat != nullptr && max_cells > 0) {
        const int32_t cap = std::min<int32_t>(max_cells, 4096);
        jfloat* cell_dst = static_cast<jfloat*>(env->GetPrimitiveArrayCritical(out_cells_flat, nullptr));
        if (cell_dst != nullptr) {
            for (int iy = 0; iy < RPC_GRID_NY && n_cells < cap; ++iy) {
                const float ym = static_cast<float>(iy) * 0.5f + 0.25f;
                const int row = iy * RPC_GRID_NX;
                for (int ix = 0; ix < RPC_GRID_NX && n_cells < cap; ++ix) {
                    const int idx = row + ix;
                    const float p = box->occ_prob[idx];
                    if (p >= 0.55f) {
                        const int off = n_cells * kCellStrideFloats;
                        cell_dst[off + 0] = -30.0f + static_cast<float>(ix) * 0.5f + 0.25f;
                        cell_dst[off + 1] = ym;
                        cell_dst[off + 2] = static_cast<float>(box->cell_class[idx]);
                        cell_dst[off + 3] = p;
                        ++n_cells;
                    }
                }
            }
            env->ReleasePrimitiveArrayCritical(out_cells_flat, cell_dst, 0);
        }
    }

    // Compute smooth road-corridor offsets + dynamic forward free-space truncation & shoulder carving
    // (1:1 mirror of Python road_corridor.py:compute_drivable_freespace)
    double l_sum = 0.0, r_sum = 0.0;
    int l_cnt = 0, r_cnt = 0;
    for (int b = 1; b < 50; ++b) {
        const float xc = box->x_center[b];
        if (std::isfinite(box->x_left[b])) {
            l_sum += static_cast<double>(box->x_left[b] - xc);
            ++l_cnt;
        }
        if (std::isfinite(box->x_right[b])) {
            r_sum += static_cast<double>(box->x_right[b] - xc);
            ++r_cnt;
        }
    }
    const float avg_l_off = (l_cnt >= 2) ? std::max(-10.0f, std::min(-2.2f, static_cast<float>(l_sum / l_cnt))) : -4.5f;
    const float avg_r_off = (r_cnt >= 2) ? std::max(2.2f, std::min(10.0f, static_cast<float>(r_sum / r_cnt))) : 4.5f;

    if (out_corridor_flat != nullptr) {
        constexpr float kEgoHalfW = 0.85f;
        constexpr float kMinPassW = 1.70f;
        constexpr float kMaxHorizonM = 55.0f;
        const float nan_f = std::numeric_limits<float>::quiet_NaN();

        float xl_free[RPC_N_Y_BINS];
        float xr_free[RPC_N_Y_BINS];
        for (int b = 0; b < RPC_N_Y_BINS; ++b) {
            xl_free[b] = box->x_center[b] + avg_l_off;
            xr_free[b] = box->x_center[b] + avg_r_off;
        }

        // 1) Dynamic radar visibility horizon (adapts to ego speed & forward point/wall reach)
        const float ego_spd = std::hypot(out.ego_state.vx_right_mps, out.ego_state.vy_fwd_mps);
        const float speed_horizon = std::max(22.0f, std::min(kMaxHorizonM, 22.0f + 2.6f * ego_spd));
        float vis_reach = 22.0f;
        float fwd_y[RPC_MAX_POINTS];
        int32_t n_fwd = 0;
        for (int32_t i = 0; i < n; ++i) {
            if (local_y[i] >= 2.0f && local_y[i] <= kMaxHorizonM && std::fabs(local_x[i]) <= 12.0f) {
                fwd_y[n_fwd++] = local_y[i];
            }
        }
        if (n_fwd > 0) {
            const int32_t p92_idx = std::min(n_fwd - 1, static_cast<int32_t>(0.92f * static_cast<float>(n_fwd - 1)));
            std::nth_element(fwd_y, fwd_y + p92_idx, fwd_y + n_fwd);
            vis_reach = std::max(vis_reach, fwd_y[p92_idx] + 4.0f);
        }
        for (int b = RPC_N_Y_BINS - 1; b >= 2; --b) {
            if (std::isfinite(box->x_left[b]) || std::isfinite(box->x_right[b])) {
                vis_reach = std::max(vis_reach, static_cast<float>(b + 1) + 3.0f);
                break;
            }
        }
        float y_stop = std::max(18.0f, std::min(kMaxHorizonM, std::max(speed_horizon, vis_reach)));

        // 2) Narrow-first close side-wall inward carving + frontal blocker scan (ignores overhead & foliage)
        if (want_dogma_cells == JNI_TRUE) {
            for (int b = 1; b < RPC_N_Y_BINS; ++b) {
                const float ym = static_cast<float>(b + 1);
                if (ym >= y_stop) break;
                const float xc = box->x_center[b];
                const int iy0 = std::max(0, static_cast<int>((ym - 0.5f) * 2.0f));
                const int iy1 = std::min(RPC_GRID_NY, iy0 + 2);

                // 2A) Narrow-first: pull left/right free edge inward down to +-0.85 m for close side walls in [0.85..2.2 m]
                const int ixl0 = std::max(0, static_cast<int>(std::floor((xc - 2.2f + 30.0f) * 2.0f)));
                const int ixl1 = std::min(RPC_GRID_NX - 1, static_cast<int>(std::ceil((xc - kEgoHalfW + 30.0f) * 2.0f)));
                for (int ix = ixl1; ix >= ixl0; --ix) {
                    bool hit = false;
                    for (int iy = iy0; iy < iy1; ++iy) {
                        const int idx = iy * RPC_GRID_NX + ix;
                        const uint8_t cls = box->cell_class[idx];
                        if (box->occ_prob[idx] >= 0.90f && (cls == RPC_CLUTTER_GUARDRAIL || cls == RPC_CLUTTER_BUILDING)) {
                            hit = true;
                            break;
                        }
                    }
                    if (hit) {
                        const float x_inner_l = -30.0f + static_cast<float>(ix) * 0.5f + 0.50f;
                        xl_free[b] = std::max(xl_free[b], std::min(xc - kEgoHalfW, x_inner_l));
                        break;
                    }
                }
                const int ixr0 = std::max(0, static_cast<int>(std::floor((xc + kEgoHalfW + 30.0f) * 2.0f)));
                const int ixr1 = std::min(RPC_GRID_NX - 1, static_cast<int>(std::ceil((xc + 2.2f + 30.0f) * 2.0f)));
                for (int ix = ixr0; ix <= ixr1; ++ix) {
                    bool hit = false;
                    for (int iy = iy0; iy < iy1; ++iy) {
                        const int idx = iy * RPC_GRID_NX + ix;
                        const uint8_t cls = box->cell_class[idx];
                        if (box->occ_prob[idx] >= 0.90f && (cls == RPC_CLUTTER_GUARDRAIL || cls == RPC_CLUTTER_BUILDING)) {
                            hit = true;
                            break;
                        }
                    }
                    if (hit) {
                        const float x_inner_r = -30.0f + static_cast<float>(ix) * 0.5f;
                        xr_free[b] = std::min(xr_free[b], std::max(xc + kEgoHalfW, x_inner_r));
                        break;
                    }
                }

                // 2B) Frontal blocker scan strictly inside the +-0.85 m center-path tube
                const int ix0 = std::max(0, static_cast<int>(std::floor((xc - kEgoHalfW + 30.0f) * 2.0f)));
                const int ix1 = std::min(RPC_GRID_NX - 1, static_cast<int>(std::ceil((xc + kEgoHalfW + 30.0f) * 2.0f)));
                int solid_cnt = 0;
                bool has_road_obj = false;
                bool hit_left = false;
                bool hit_right = false;
                int cols_hit = 0;
                for (int ix = ix0; ix <= ix1; ++ix) {
                    bool col_occ = false;
                    for (int iy = iy0; iy < iy1; ++iy) {
                        const int idx = iy * RPC_GRID_NX + ix;
                        const uint8_t cls = box->cell_class[idx];
                        if (box->occ_prob[idx] >= 0.90f &&
                            (cls == RPC_CLUTTER_OBJECT || cls == RPC_CLUTTER_GUARDRAIL || cls == RPC_CLUTTER_BUILDING)) {
                            ++solid_cnt;
                            col_occ = true;
                            if (cls == RPC_CLUTTER_OBJECT) has_road_obj = true;
                        }
                    }
                    if (col_occ) {
                        ++cols_hit;
                        const float x_cell = -30.0f + static_cast<float>(ix) * 0.5f + 0.25f;
                        if (x_cell <= xc + 0.15f) hit_left = true;
                        if (x_cell >= xc - 0.15f) hit_right = true;
                    }
                }
                const bool crosses_center = (cols_hit >= 3) || (cols_hit >= 2 && hit_left && hit_right);
                if (solid_cnt >= 2 && (has_road_obj || crosses_center)) {
                    y_stop = std::min(y_stop, std::max(2.0f, ym - 0.5f));
                    break;
                }
            }
        }

        // 3) Track obstacle truncation & shoulder carving (confirmed/coasted dynamic & static tracks)
        for (int32_t i = 0; i < n_tr; ++i) {
            const RpcTrackOutput& t = box->tracks[i];
            if (t.state != RPC_TRACK_STATE_CONFIRMED && t.state != RPC_TRACK_STATE_COASTED) continue;
            if (t.y < 1.2f || t.y > y_stop + 3.0f) continue;

            const float half_l = 0.5f * std::max(t.major_size, 1.0f);
            const float half_w = 0.5f * std::max(t.minor_size, 0.8f);
            const float y_near = std::max(1.0f, t.y - half_l);
            const float y_far = std::min(kMaxHorizonM, t.y + half_l);
            const int b_near = std::max(0, std::min(RPC_N_Y_BINS - 1, static_cast<int>(std::floor(y_near)) - 1));
            const float xc = box->x_center[b_near];
            const float d_lat = t.x - xc;

            if (std::fabs(d_lat) <= (kEgoHalfW + half_w)) {
                // Directly in ego path -> truncate drivable corridor right at near bumper
                y_stop = std::min(y_stop, std::max(2.0f, y_near - 0.5f));
            } else {
                // Shoulder obstacle -> carve inward cleanly around its inner edge
                const int b0 = std::max(0, static_cast<int>(std::floor(y_near - 0.5f)) - 1);
                const int b1 = std::min(RPC_N_Y_BINS - 1, static_cast<int>(std::ceil(y_far + 0.5f)) - 1);
                for (int b = b0; b <= b1; ++b) {
                    if (d_lat < 0.0f) {
                        xl_free[b] = std::max(xl_free[b], t.x + half_w + 0.35f);
                    } else {
                        xr_free[b] = std::min(xr_free[b], t.x - half_w - 0.35f);
                    }
                    if ((xr_free[b] - xl_free[b]) < kMinPassW) {
                        y_stop = std::min(y_stop, std::max(2.0f, static_cast<float>(b + 1) - 0.5f));
                    }
                }
            }
        }

        // 4) Asymmetric temporal EMA (fast shrink 0.65 on obstacles, smooth expand 0.18 when clear)
        const float alpha_len = (y_stop < box->drivable_len_smooth) ? 0.65f : 0.18f;
        box->drivable_len_smooth = alpha_len * y_stop + (1.0f - alpha_len) * box->drivable_len_smooth;
        box->drivable_len_smooth = std::max(2.0f, std::min(kMaxHorizonM, box->drivable_len_smooth));

        float corr[RPC_N_Y_BINS * 3];
        for (int b = 0; b < RPC_N_Y_BINS; ++b) {
            corr[b] = box->x_center[b];
            const float ym = static_cast<float>(b + 1);
            if (ym <= box->drivable_len_smooth) {
                corr[RPC_N_Y_BINS + b] = xl_free[b];
                corr[2 * RPC_N_Y_BINS + b] = xr_free[b];
            } else {
                corr[RPC_N_Y_BINS + b] = nan_f;
                corr[2 * RPC_N_Y_BINS + b] = nan_f;
            }
        }
        env->SetFloatArrayRegion(out_corridor_flat, 0, RPC_N_Y_BINS * 3, corr);
    }

    if (out_meta_flat != nullptr) {
        float meta[kMetaLen] = {
            static_cast<float>(n_tr),
            static_cast<float>(n_cells),
            out.proc_time_ms * 1000.0f,
            out.ego_state.vx_right_mps,
            out.ego_state.vy_fwd_mps,
            out.ego_state.yaw_rate_radps,
            static_cast<float>(out.ego_state.is_standstill),
            static_cast<float>(out.ego_state.source_tier),
            avg_l_off,
            avg_r_off,
            static_cast<float>(n_st),
            out.ego_state.delta_x_m,
            out.ego_state.delta_y_m,
            out.ego_state.delta_yaw_rad,
            out.ego_state.ransac_inlier_ratio
        };
        env->SetFloatArrayRegion(out_meta_flat, 0, kMetaLen, meta);
    }

    return 0;
}

}  // extern "C"
