/**
 * ========================================================================================
 * Android JNI Bridge (`jni/jni_bridge.cpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Connects Kotlin `com.bajajauto.roadsense.perception.RadarPerceptionNative` on Android
 *   to the C API (`include/rpc_api.h`) using zero-per-frame-allocation scratch buffers.
 *
 * HOW IT WORKS:
 *   - Each engine instance owns a heap-allocated `JniEngineBox` holding the opaque
 *     `RpcEngineHandle*` plus pre-allocated output arrays (`tracks`, `structs`, `y_bins`,
 *     `occ_prob`, `cell_class`) so worker threads never hit Android's 1 MB stack limit.
 *   - Unpacks float-array `RpcProfile` overrides from Kotlin via `unpack_profile_array()`,
 *     runs `rpc_engine_process_frame()`, and copies compact strided float outputs back
 *     into caller-provided JVM arrays (`18` floats/track, `10` floats/struct, `4` floats/cell).
 *
 * NOTE: Not compiled into PC `radar_perception.dll`; built only via Android NDK CMake.
 * ========================================================================================
 */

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

constexpr int32_t kTrackStrideFloats = 18;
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
    float x_left_free[RPC_N_Y_BINS];
    float x_right_free[RPC_N_Y_BINS];
    uint8_t left_solid[RPC_N_Y_BINS];
    uint8_t right_solid[RPC_N_Y_BINS];
    float occ_prob[RPC_GRID_CELLS];
    uint8_t cell_class[RPC_GRID_CELLS];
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
    out.out_x_left_free_m = box->x_left_free;
    out.out_x_right_free_m = box->x_right_free;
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
            dst[14] = t.z;
            dst[15] = static_cast<float>(t.semantic_source);
            dst[16] = static_cast<float>(t.adas_zone);
            dst[17] = static_cast<float>(t.class_confidence_pct);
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

    // Smooth road-corridor offsets + Stage 2C dynamic drivable free-space from shared C++17 core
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
        const float nan_f = std::numeric_limits<float>::quiet_NaN();
        float corr[RPC_N_Y_BINS * 3];
        for (int b = 0; b < RPC_N_Y_BINS; ++b) {
            corr[b] = box->x_center[b];
            const float ym = static_cast<float>(b + 1);
            if (ym <= out.drivable_length_m) {
                corr[RPC_N_Y_BINS + b] = box->x_left_free[b];
                corr[2 * RPC_N_Y_BINS + b] = box->x_right_free[b];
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
