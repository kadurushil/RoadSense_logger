#ifndef RPC_TYPES_H
#define RPC_TYPES_H

/**
 * ========================================================================================
 * C ABI Data Structures & Constants (`include/rpc_types.h`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Defines every fixed-size POD struct, enum/macro constant, and array capacity shared
 *   across the C++17 core, Android JNI bridge, and PC ctypes (`native_engine.py`) wrapper.
 *
 * HOW IT WORKS:
 *   - Pure C99/C11-compatible header (`extern "C"`) with zero STL or platform types.
 *   - All buffers are bounded by compile-time `RPC_MAX_*` constants so both PC and Android
 *     execute with zero per-frame heap allocation and fixed ABI struct layouts.
 *   - Track IDs are partitioned by semantic origin:
 *       * `1..10000`     (`RPC_DYNAMIC_TID_START`)  -> Dynamic IMM-EKF tracks
 *       * `10001..20000` (`RPC_STATIC_TID_START`)   -> DOGMa static objects
 *       * `20001+`       (`RPC_PROMOTED_TID_START`) -> Scene-promoted poles / barriers
 *
 * VS. OLD ONBOARD TI TLV3 TRACKER:
 *   The legacy TI MRR120 TLV3 output carried only `(tid, x, y, vx, vy)` with no confidence,
 *   class, covariance, semantic source, ADAS zone, occupancy grid, or scene structure list.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/native_engine.py` (`ctypes.Structure` mirrors)
 *                `tools/radar_perception_core/data_models.py`
 * ========================================================================================
 */

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Fixed upper bounds (zero per-frame heap allocation across PC & Android) */
#define RPC_MAX_POINTS          1024
#define RPC_MAX_DYNAMIC_TRACKS  64
#define RPC_MAX_STATIC_TRACKS   64
#define RPC_MAX_TRACKS          128
#define RPC_MAX_STRUCTURES      64
#define RPC_GRID_NX             120
#define RPC_GRID_NY             160
#define RPC_GRID_CELLS          (RPC_GRID_NX * RPC_GRID_NY)
#define RPC_N_Y_BINS            60
#define RPC_AZ_LUT_MAX          32

/* Motion classes (PointAnnotations.motion_class) */
#define RPC_MOTION_STATIC            0
#define RPC_MOTION_DYNAMIC           1
#define RPC_MOTION_JITTER_AMBIGUOUS  2

/* Multipath / DSP artifact flags (PointAnnotations.multipath_flag) */
#define RPC_MULTIPATH_NONE                 0
#define RPC_MULTIPATH_SIDELOBE             1
#define RPC_MULTIPATH_DOUBLE_BOUNCE        2
#define RPC_MULTIPATH_WAKE                 3
#define RPC_MULTIPATH_MIRROR_WALL          4
#define RPC_MULTIPATH_BPM_GHOST            5
#define RPC_MULTIPATH_PARALLEL_WALL_BOUNCE 6

/* Semantic clutter hints (points & occupancy grid cells) */
#define RPC_CLUTTER_OBJECT        0
#define RPC_CLUTTER_FOLIAGE       1
#define RPC_CLUTTER_OVERHEAD_SIGN 2
#define RPC_CLUTTER_GUARDRAIL     3
#define RPC_CLUTTER_MULTIPATH     4
#define RPC_CLUTTER_NOISE         5
#define RPC_CLUTTER_BUILDING      6

/* BEV scene zone codes */
#define RPC_ZONE_DRIVABLE_ROAD    0
#define RPC_ZONE_ROAD_BOUNDARY    1
#define RPC_ZONE_BEYOND_STRUCTURE 2

/* Track lifecycle states (aligned with RoadSense RadarTrack.kt) */
#define RPC_TRACK_STATE_FREE      0
#define RPC_TRACK_STATE_TENTATIVE 1
#define RPC_TRACK_STATE_CONFIRMED 3
#define RPC_TRACK_STATE_COASTED   4
#define RPC_TRACK_STATE_DEAD      5

/* Track ID namespaces */
#define RPC_DYNAMIC_TID_START     1
#define RPC_STATIC_TID_START      10001
#define RPC_PROMOTED_TID_START    20001

/* Ego-motion source tiers */
#define RPC_EGO_TIER_CAN_GYRO     0
#define RPC_EGO_TIER_IMU_RANSAC   1
#define RPC_EGO_TIER_PURE_RADAR   2
#define RPC_EGO_TIER_ZUPT_LOCKED  3

/* Track class hints */
#define RPC_CLASS_UNKNOWN         0
#define RPC_CLASS_VEHICLE         1
#define RPC_CLASS_VRU             2
#define RPC_CLASS_STATIC_OBSTACLE 3
#define RPC_CLASS_PARKED_VEHICLE  4
#define RPC_CLASS_STATIC_HAZARD   5
#define RPC_CLASS_POLE            6
#define RPC_CLASS_WALL_BARRIER    7
/* Stage B Vision-supervised fine dynamic classes (Plan #138) */
#define RPC_CLASS_CAR             8
#define RPC_CLASS_TRUCK_BUS       9
#define RPC_CLASS_TWO_WHEELER     10
#define RPC_CLASS_PEDESTRIAN      11

/* Stage B classifier operating mode (Plan #138) */
#define RPC_STAGE_B_OFF           0
#define RPC_STAGE_B_SHADOW        1
#define RPC_STAGE_B_ACTIVE        2

/* Semantic origin of track output (Plan #136) */
#define RPC_SEMANTIC_SOURCE_DYNAMIC_EKF    0
#define RPC_SEMANTIC_SOURCE_DOGMA_STATIC   1
#define RPC_SEMANTIC_SOURCE_SCENE_PROMOTED 2

/* Curved ego-trajectory ADAS relevance zones (Plan #136) */
#define RPC_ADAS_ZONE_IN_PATH       0
#define RPC_ADAS_ZONE_ADJACENT_LANE 1
#define RPC_ADAS_ZONE_OUTER_CONTEXT 2

/* Scene structure labels */
#define RPC_STRUCT_BUILDING       0
#define RPC_STRUCT_WALL           1
#define RPC_STRUCT_HARD_GUARD     2
#define RPC_STRUCT_ROAD_OBJECT    3
#define RPC_STRUCT_POLE_EXEMPT    4
#define RPC_STRUCT_FOLIAGE_CURB   5

/* Drivable free-space corridor blocker codes */
#define RPC_BLOCKED_OPEN          0
#define RPC_BLOCKED_DYNAMIC       1
#define RPC_BLOCKED_STATIC        2
#define RPC_BLOCKED_WALL          3
#define RPC_BLOCKED_SQUEEZE       4

/**
 * Calibrated AWR1843BOOST physics parameters (mirrors RadarSensorProfile).
 */
typedef struct RpcProfile {
    float sigma_r_m;
    float sigma_theta_deg_boresight;
    float sigma_vr_mps_floor;
    float static_doppler_floor_mps;
    float moving_world_vr_static_gate_mps;

    float sigma_z0_m;
    float sigma_z_per_meter_range;
    float z_reliable_max_range_m;
    float overhead_z_min_m;
    float ground_z_max_m;

    float cfar_snr_ref_db;
    float cfar_snr_slope_db_per_dec;
    int32_t lut_len;
    float azimuth_grid_deg[RPC_AZ_LUT_MAX];
    float two_way_gain_lut_db[RPC_AZ_LUT_MAX];

    float foliage_excess_snr_max_db;
    float foliage_snr_var_min_db2;
    float foliage_micro_doppler_min_mps;

    float sidelobe_dr_m;
    float sidelobe_dvr_mps;
    float sidelobe_min_daz_deg;
    float sidelobe_min_dsnr_db;
    float double_bounce_dr_m;
    float double_bounce_dvr_mps;
    float double_bounce_max_daz_deg;
    float double_bounce_min_dsnr_db;
    float wake_behind_min_m;
    float wake_behind_max_m;
    float wake_max_daz_deg;
    float wake_min_dsnr_db;

    float mount_x_right_m;
    float mount_y_fwd_m;
    float phone_yaw_sign;
    float bpm_unambiguous_vel_mps;
    float z_sign;

    /* Stage 2D: Semantic Static Promotion & ADAS Object Gate (Plan #136) */
    int32_t enable_semantic_promotion;
    float pole_promote_max_d_center_m;
    float wall_promote_max_d_center_m;
    float in_path_half_width_m;
    float adjacent_lane_half_width_m;
    /* Stage B: Vision-Supervised Probabilistic Track Classifier & Noise Gate (Plan #138) */
    int32_t stage_b_mode;
} RpcProfile;

/**
 * Optional external ego-motion assist (set unavailable floats to NaN).
 */
typedef struct RpcEgoHint {
    int32_t can_valid;
    float can_speed_mps;
    float can_yaw_rate_radps;
    int32_t can_imu_stuck;
    float phone_yaw_rate_radps;
    float phone_gyro_norm_radps;
    float gnss_speed_mps;
    float wheel_speed_mps;
} RpcEgoHint;

/**
 * Estimated ego kinematics and frame-to-frame sensor displacement.
 */
typedef struct RpcEgoState {
    float vx_right_mps;
    float vy_fwd_mps;
    float yaw_rate_radps;
    int32_t is_standstill;
    int32_t source_tier;
    float delta_x_m;
    float delta_y_m;
    float delta_yaw_rad;
    float ransac_inlier_ratio;
} RpcEgoState;

/**
 * Unified Dynamic (IDs 1..9999) & Static (IDs 10001+) tracked object.
 */
typedef struct RpcTrackOutput {
    int32_t tid;
    float x;
    float y;
    float vx;
    float vy;
    float ax;
    float ay;
    float major_size;
    float minor_size;
    float orientation_deg;
    int32_t state;
    int32_t is_stationary;
    float existence_prob;
    int32_t confidence_pct;
    int32_t num_points;
    float excess_snr_mean;
    int32_t class_hint;
    int32_t age_frames;
    int32_t hits;
    int32_t misses;
    float z;
    int32_t semantic_source;
    int32_t adas_zone;
    int32_t class_confidence_pct;
    int32_t p_real_pct;
} RpcTrackOutput;

/**
 * Classified BEV structure from SceneStructureAnalyzer (/radar/sceneanalyzer).
 */
typedef struct RpcSceneStructure {
    int32_t label;          /* RPC_STRUCT_* */
    int32_t sid_num;        /* Persistent ID number (e.g. 1 -> "B1"/"W1", 0 if none) */
    float cx_m;
    float cy_m;
    float l_maj_m;
    float l_min_m;
    float angle_rad;
    float area_m2;
    float eig_ratio;
    float min_d_center_m;
} RpcSceneStructure;

/**
 * Caller-supplied output buffers for a single radar frame.
 * Any optional buffer pointer may be NULL if the caller does not need that output.
 */
typedef struct RpcFrameOutput {
    /* Ego state & runtime timing */
    RpcEgoState ego_state;
    float proc_time_ms;
    float left_guardrail_x;
    float right_guardrail_x;

    /* Per-point annotations (caller allocates >= num_points elements, or NULL) */
    float* out_range_m;
    float* out_azimuth_rad;
    float* out_world_vr_mps;
    float* out_excess_snr_db;
    float* out_z_trust_weight;
    uint8_t* out_motion_class;
    uint8_t* out_multipath_flag;
    int32_t* out_assigned_track_id;
    uint8_t* out_clutter_hint;
    uint8_t* out_scene_zone;

    /* Tracks (caller allocates tracks_capacity, engine writes num_tracks) */
    RpcTrackOutput* out_tracks;
    int32_t tracks_capacity;
    int32_t num_tracks;

    /* Scene structures (caller allocates structures_capacity, engine writes num_structures) */
    RpcSceneStructure* out_structures;
    int32_t structures_capacity;
    int32_t num_structures;

    /* Road corridor 60-bin arrays (caller allocates >= 60 elements, or NULL) */
    float* out_y_bins_m;
    float* out_x_center_m;
    float* out_x_left_wall_m;
    float* out_x_right_wall_m;
    uint8_t* out_left_solid_mask;
    uint8_t* out_right_solid_mask;

    /* Full 160x120 grid snapshots (caller allocates >= 19200 elements, or NULL to skip) */
    int32_t build_grid_snapshot;
    float* out_occ_prob;
    uint8_t* out_cell_class;
    uint8_t* out_zone_grid;

    /* Dynamic 20 Hz drivable free-space envelope (Stage 2C; optional, may be NULL) */
    float* out_x_left_free_m;
    float* out_x_right_free_m;
    float drivable_length_m;
    int32_t blocked_by;     /* RPC_BLOCKED_* */
} RpcFrameOutput;

#ifdef __cplusplus
}
#endif

#endif /* RPC_TYPES_H */
