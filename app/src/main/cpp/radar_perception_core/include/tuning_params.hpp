#pragma once

/**
 * ========================================================================================
 * RoadSense Custom Radar Perception Core — Centralized C++17 Tuning (`tuning_params.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   The single authoritative home for ALL compile-time algorithm parameters, thresholds,
 *   gates, EMA smoothing alphas, process-noise sigmas, and track lifecycle limits across
 *   every stage of the shared C++17 Radar Perception Engine (used by both Android NDK
 *   live tracking and PC `radar_perception.dll`).
 *
 * HOW IT WORKS:
 *   - All structs are `constexpr` and exposed via `inline constexpr TrackerTuning kTuning{};`.
 *   - Zero runtime memory or CPU overhead: the compiler constant-folds every field directly
 *     into machine instructions while keeping all knobs readable and editable in one place.
 *   - Exact `float` vs `double` types match the original C++ implementation so floating-point
 *     rounding remains 100% identical to the pre-refactor native DLL.
 *
 * PYTHON MIRROR:
 *   1:1 mirror of `tools/radar_perception_core/tuning.py` (`TrackerTuning` / `DEFAULT_TUNING`).
 *   Keep field names, units, and default values strictly synchronized across both files.
 * ========================================================================================
 */

#include <cstdint>

namespace rpc {

// ---------------------------------------------------------------------------
// Stage 0: Ego-Motion & Deterministic Doppler RANSAC
// ---------------------------------------------------------------------------
struct EgoMotionTuning {
    // --- Deterministic 2-point Doppler RANSAC (src/ego/doppler_ransac.cpp) ---
    double ransac_inlier_thresh_mps = 0.55;      // Max |vr + vx*sin + vy*cos| for static inlier (m/s) [range: 0.3..1.0]
    double ransac_min_range_m = 1.5;             // Ignore near-bumper points below this range (m) [range: 0.5..3.0]
    double ransac_max_range_m = 80.0;            // Ignore noisy far returns above this range (m) [range: 40.0..120.0]
    int32_t ransac_min_points = 4;               // Minimum valid points required to run RANSAC [range: 3..10]
    double ransac_fwd_uy_min = 0.35;             // Min cos(az) for forward-only Hyp-0 median seed [range: 0.2..0.7]
    double ransac_vy_min_mps = -15.0;            // Reverse ego speed lower clamp (m/s) [clamp: -20.0..0.0]
    double ransac_vy_max_mps = 45.0;             // Forward ego speed upper clamp (m/s, ~162 km/h) [clamp: 20.0..60.0]
    double ransac_vx_max_abs_mps = 4.0;          // Max lateral ego slip speed clamp (m/s) [clamp: 1.0..8.0]
    double ransac_pair_det_min = 0.16;           // Min |sin(th_i - th_j)| determinant for 2-pt pair [range: 0.08..0.4]
    int32_t ransac_max_seed_samples = 16;        // Strided point cap for deterministic O(K^2) pairing [range: 8..32]
    int32_t ransac_min_ls_inliers = 3;           // Min consensus inliers before 2x2 LS refinement [range: 3..8]
    double ransac_lat_reg = 2.0;                 // Tikhonov L2 regularization on lateral vx [range: 0.5..10.0]
    double ransac_lon_reg = 0.02;                // Tikhonov L2 regularization on longitudinal vy [range: 0.0..0.5]
    double ransac_det2_min = 1e-6;               // Singular matrix guard for 2x2 LS inversion [clamp: > 0]

    // --- Wheel-speed reverse polarity & standstill anchor checks ---
    double wheel_reverse_vy_thresh_mps = -0.45;  // Flip unsigned wheel speed negative if RANSAC vy < this [range: -1.0..-0.2]
    double wheel_reverse_min_inlier = 0.45;      // Min RANSAC inlier ratio to trust reverse polarity flip [range: 0.3..0.8]
    double zero_vr_thresh_mps = 0.50;            // |vr| ceiling to count stationary roadside anchor (m/s) [range: 0.3..0.8]
    int32_t zero_vr_min_anchors = 4;             // Min zero-Doppler anchors to hold standstill lock [range: 2..8]
    double imu_still_gyro_radps = 0.06;          // Phone gyro norm below this confirms stillness (rad/s) [range: 0.02..0.12]

    // --- Runtime stuck-CAN watchdogs ---
    double can_legit_zero_spd_mps = 0.25;        // CAN speed below this is real stop if IMU/anchors agree [range: 0.1..0.5]
    double can_spd_stuck_eps_mps = 1e-4;         // Consecutive CAN speed delta below this = frozen (m/s) [clamp: > 0]
    double can_spd_stuck_diff_mps = 0.85;        // Min |vy_r - ext_spd| discrepancy to suspect stuck CAN [range: 0.5..2.0]
    double can_spd_stuck_min_inlier = 0.50;      // Min RANSAC inlier ratio to flag stuck CAN speed [range: 0.35..0.8]
    int32_t can_spd_stuck_min_pts = 8;           // Min radar points to flag stuck CAN speed [range: 4..16]
    int32_t can_spd_stuck_streak = 10;           // Consecutive stuck frames before RANSAC fallback [range: 5..25]
    double can_spd_recover_diff_mps = 0.65;      // Max |vy_r - ext_spd| to clear stuck CAN flag (m/s) [range: 0.3..1.0]

    double can_yaw_active_eps_radps = 1e-3;      // |can_yaw| above this proves CAN IMU is alive (rad/s) [clamp: > 0]
    double can_yaw_stuck_min_spd_mps = 1.0;      // Ego speed above which stuck-zero CAN yaw is checked [range: 0.5..3.0]
    double can_yaw_stuck_phone_min_radps = 0.06; // Phone yaw above this confirms turn during 0 CAN yaw [range: 0.03..0.15]
    int32_t can_yaw_stuck_streak = 8;            // Consecutive frames before switching to phone gyro [range: 4..20]

    // --- Tiered velocity fusion & zero-lag RANSAC blending ---
    int32_t ransac_strong_min_pts = 8;           // Min points for zero-lag RANSAC + CAN speed blend [range: 4..16]
    double ransac_strong_min_inlier = 0.48;      // Min inlier ratio for zero-lag RANSAC + CAN speed blend [range: 0.3..0.8]
    double ransac_blend_max_diff_mps = 1.5;      // Max |vy_r - ext_spd| for blending (rejects truck hijack) [range: 0.8..3.0]
    double ransac_blend_wheel_weight = 0.55;     // RANSAC weight when direct VCU wheel speed is active [range: 0.0..1.0]
    double ransac_blend_tlv5_weight = 0.70;      // RANSAC weight when only lagged TLV5 speed is active [range: 0.0..1.0]
    double ransac_fallback_min_inlier = 0.35;    // Min inlier ratio in IMU+RANSAC / pure-radar fallback [range: 0.2..0.6]
    double ransac_fallback_vx_decay = 0.8;       // Lateral vx decay when RANSAC consensus is weak [range: 0.5..0.95]
    double ransac_fallback_vy_decay = 0.9;       // Longitudinal vy decay when RANSAC consensus is weak [range: 0.7..0.98]

    // --- EMA smoothing & straight-road deadbands ---
    double alpha_v_can = 0.88;                   // Velocity EMA alpha with CAN speed (fast braking) [range: 0.5..1.0]
    double alpha_v_radar = 0.45;                 // Velocity EMA alpha in pure-radar fallback mode [range: 0.2..0.8]
    double alpha_w_can = 0.65;                   // Yaw-rate EMA alpha for chassis-bolted CAN gyro [range: 0.3..0.9]
    double alpha_w_phone = 0.20;                 // Yaw-rate EMA alpha for windshield Phone IMU [range: 0.1..0.5]
    double alpha_w_fallback = 0.40;              // Yaw-rate EMA alpha when neither gyro is active [range: 0.2..0.8]
    double yaw_deadband_phone_radps = 0.035;     // Zero-clamp phone yaw jitter below this (rad/s) [range: 0.01..0.06]
    double yaw_deadband_can_radps = 0.012;       // Zero-clamp CAN yaw drift below this (rad/s) [range: 0.005..0.03]

    // --- Grade-safe ZUPT standstill lock & phone gyro bias learning ---
    double gnss_stopped_mps = 0.35;              // GNSS speed below this supports standstill (m/s) [range: 0.2..0.8]
    double zupt_can_stop_spd_mps = 0.14;         // CAN speed stop entry threshold (m/s) [range: 0.05..0.3]
    double zupt_can_stop_gyro_radps = 0.06;      // Gyro norm stop entry threshold (CAN mode) (rad/s) [range: 0.02..0.12]
    double zupt_can_move_spd_mps = 0.28;         // CAN speed move exit threshold (m/s) [range: 0.15..0.6]
    double zupt_can_move_gyro_radps = 0.10;      // Gyro norm move exit threshold (CAN mode) (rad/s) [range: 0.05..0.2]
    double zupt_radar_stop_spd_mps = 0.25;       // Pure-radar speed stop entry threshold (m/s) [range: 0.1..0.5]
    double zupt_radar_stop_med_vr_mps = 0.25;    // Median |vr| stop entry threshold (m/s) [range: 0.1..0.5]
    double zupt_radar_stop_gyro_radps = 0.05;    // Gyro norm stop entry threshold (radar mode) (rad/s) [range: 0.02..0.1]
    double zupt_radar_move_spd_mps = 0.45;       // Pure-radar speed move exit threshold (m/s) [range: 0.25..0.8]
    double zupt_radar_move_med_vr_mps = 0.45;    // Median |vr| move exit threshold (m/s) [range: 0.25..0.8]
    double zupt_radar_move_gyro_radps = 0.09;    // Gyro norm move exit threshold (radar mode) (rad/s) [range: 0.05..0.2]
    int32_t zupt_stop_streak = 3;                // Consecutive stop frames before ZUPT lock engages [range: 2..6]
    int32_t zupt_move_streak = 2;                // Consecutive move frames before ZUPT lock releases [range: 1..4]
    double phone_gyro_bias_max_radps = 0.04;     // Only learn phone gyro zero-bias below this (rad/s) [range: 0.02..0.08]
    double phone_gyro_bias_alpha = 0.05;         // Slow EMA rate for online gyro bias learning [range: 0.01..0.15]
};

// ---------------------------------------------------------------------------
// Stage 1: Physics Preprocessor & Non-Destructive Multipath Tagger
// ---------------------------------------------------------------------------
struct PhysicsTuning {
    // --- Adaptive motion classification (src/physics/physics_preprocessor.cpp) ---
    double standstill_amb_ratio = 0.65;          // Ambiguous jitter floor = ratio * static_doppler_floor [range: 0.4..0.85]
    double moving_base_gate_min_mps = 0.90;      // Minimum floor on moving static-vs-dynamic gate (m/s) [range: 0.6..1.3]
    double moving_gate_base_mps = 0.78;          // Base term in azimuth/yaw adaptive moving gate (m/s) [range: 0.5..1.2]
    double moving_gate_lat_speed_gain = 0.10;    // Gain on ego_spd * |sin(az)| [range: 0.04..0.20]
    double moving_gate_yaw_gain = 0.55;          // Gain on |yaw_rate_radps| [range: 0.2..1.0]

    // --- Static occupancy & facade prior demotion + BPM folding guard ---
    double bpm_fold_tol_mps = 3.5;               // Distance to +-k*v_unamb (15.18 m/s) to flag BPM fold [range: 1.5..5.0]
    double static_wall_demote_wvr_mps = 1.40;    // Breakout speed required on mature static cells (m/s) [range: 1.0..3.0]
    double static_wall_standstill_hi_wvr_mps = 7.0; // Demote high-speed ghosts on static cells when stopped [range: 4.0..12.0]
    double facade_demote_wvr_mps = 1.35;         // Breakout speed required on ZONE_ROAD_BOUNDARY (m/s) [range: 1.0..3.5]

    // --- Cluster-level static veto (parked-car Doppler FFT leakage) ---
    double anchor_max_wvr_mps = 0.72;            // Max |world_vr| for stationary anchor point (m/s) [range: 0.4..1.0]
    double anchor_min_range_m = 1.5;             // Min range for stationary anchor point (m) [range: 1.0..3.0]
    double anchor_min_snr_db = 18.5;             // Min raw SNR (dB) to act as metallic static anchor [range: 14.0..24.0]
    double anchor_radius_m = 0.85;               // Spatial radius around anchor for leakage veto (m) [range: 0.5..1.5]
    double anchor_strong_snr_db = 21.0;          // Strong single-anchor SNR threshold (dB) [range: 18.0..28.0]
    double anchor_strong_dsnr_db = 2.0;          // Required (anchor_snr - tail_snr) margin (dB) [range: 1.0..6.0]
    double fft_leak_max_wvr_mps = 2.05;          // Max |world_vr| eligible for FFT leakage demotion (m/s) [range: 1.2..3.0]
    int32_t fft_leak_min_anchors = 2;            // Min nearby static anchors to demote leakage tail [range: 1..4]

    // --- Near-bumper / FOV geometry noise mask (src/physics/multipath_tagger.cpp) ---
    double bad_geom_min_range_m = 1.35;          // Tag front-bumper reflections below this as NOISE (m) [range: 0.8..2.0]
    double bad_geom_min_y_m = 1.0;               // Tag points behind/on bumper line as NOISE (m) [range: 0.5..2.0]
    double bad_geom_max_abs_az_deg = 62.0;       // Tag extreme off-FOV azimuths as NOISE (deg) [range: 55.0..75.0]

    // --- Multipath Detector 0: 3-TX BPM TX2 elevation phase-inversion ghost ---
    double bpm_ghost_fold_elev_deg = 19.0;       // |elev| cutoff when near BPM velocity fold (deg) [range: 15.0..25.0]
    double bpm_ghost_max_excess_snr_db = 3.0;    // Preserve bright metallic reflectors (>=3 dB excess SNR) from false BPM tagging [range: 0.0..6.0]
    double bpm_ghost_extreme_elev_deg = 27.0;    // (Legacy/unused on non-folded points to protect broken-Z close vehicles)
    double bpm_ghost_z_low_m = -5.5;             // Underground Z cutoff (m) [range: -8.0..-3.0]
    double bpm_ghost_z_high_m = 6.5;             // Sky Z cutoff (m) [range: 4.5..10.0]

    // --- Multipath Detector 6: Behind-structure dynamic mirror suppression ---
    double beyond_struct_max_snr_db = 2.0;       // Only flag behind-wall dynamic points if dim (<2 dB) or far outside road [range: 0.0..6.0]
    double beyond_struct_far_abs_x_m = 6.5;      // Lateral distance beyond which behind-structure dynamic points are always flagged (m) [range: 4.0..10.0]

    // --- Multipath Detectors 2 & 3: Double-bounce & Trailing wake guards ---
    double double_bounce_min_r_m = 2.5;          // Min primary reflector range for 2R double-bounce (m) [range: 1.5..5.0]
    double double_bounce_max_r_m = 35.0;         // Max primary reflector range for 2R double-bounce (m) [range: 20.0..50.0]
    double wake_min_r_m = 3.0;                   // Min primary reflector range for trailing wake (m) [range: 1.5..5.0]
    double wake_max_dvr_mps = 0.55;              // Max |vr_j - vr_i| for trailing wake ghost (m/s) [range: 0.3..1.0]

    // --- Multipath Detector 4: Mirror-wall ghost ---
    double mirror_beyond_wall_pad_m = 0.6;       // Min distance outside wall to suspect mirror ghost (m) [range: 0.3..1.5]
    double mirror_inside_road_pad_m = 0.3;       // Min margin inside wall for real source target (m) [range: 0.1..1.0]
    double mirror_max_dx_m = 1.8;                // Max lateral error to reflected x_mirror (m) [range: 0.8..3.0]
    double mirror_max_dy_m = 2.2;                // Max longitudinal error to source y (m) [range: 1.0..4.0]
    double mirror_max_dvr_mps = 0.9;             // Max Doppler difference to source target (m/s) [range: 0.4..1.5]
    double mirror_min_dsnr_db = 3.0;             // Source must exceed mirror ghost SNR by this (dB) [range: 1.0..8.0]

    // --- Multipath Detector 5: Parallel-wall vr ~ 0 double-bounce ---
    double pwall_min_ego_spd_mps = 2.0;          // Only active when ego speed >= this (m/s) [range: 1.0..4.0]
    double pwall_min_y_m = 1.2;                  // Near-wall bounce longitudinal band start (m) [range: 0.5..3.0]
    double pwall_max_y_m = 10.5;                 // Near-wall bounce longitudinal band end (m) [range: 6.0..15.0]
    double pwall_min_abs_x_m = 1.2;              // Near-wall bounce lateral band start (m) [range: 0.8..2.0]
    double pwall_max_abs_x_m = 6.0;              // Near-wall bounce lateral band end (m) [range: 3.5..9.0]
    double pwall_max_abs_vr_mps = 1.15;          // Raw Doppler near zero ceiling (m/s) [range: 0.6..1.8]
    double pwall_min_abs_wvr_mps = 1.6;          // World-vr floor to avoid flagging true static (m/s) [range: 1.0..2.5]
    double pwall_wall_dist_m = 2.2;              // Proximity to smoothed guardrail line (m) [range: 1.0..3.5]
    double pwall_nbr_dx_m = 1.6;                 // Static neighbor lateral search radius (m) [range: 0.8..2.5]
    double pwall_nbr_dy_m = 2.2;                 // Static neighbor longitudinal search radius (m) [range: 1.0..3.5]
    int32_t pwall_nbr_min_count = 2;             // Min nearby static points to confirm adjacent wall [range: 1..4]
};

// ---------------------------------------------------------------------------
// Stage 2A: DOGMa Static Occupancy Grid & World-Anchored Static Tracker
// ---------------------------------------------------------------------------
struct OccupancyGridTuning {
    // --- Free-space ray carving samples ---
    float ray_fracs[6] = {0.20f, 0.35f, 0.50f, 0.65f, 0.78f, 0.88f}; // Normalized ray-carve steps

    // --- Mature static prior & temporal decay ---
    float mature_log_odds = 2.2f;                // Log-odds threshold for mature static prior mask [range: 1.5..4.0]
    float mature_hits = 2.5f;                    // Hit count threshold for mature static prior mask [range: 1.5..5.0]
    float decay_log_odds = 0.965f;               // Per-frame (50ms) log-odds decay multiplier [range: 0.90..0.99]
    float decay_hits = 0.97f;                    // Per-frame (50ms) hit-count decay multiplier [range: 0.90..0.99]

    // --- Dynamic-first carve-out & point claiming ---
    double dyn_carve_pad_m = 0.45;               // OBB pad when erasing stale static log-odds under D* (m) [range: 0.2..1.0]
    float dyn_carve_hits_mult = 0.25f;           // Multiplier on hits inside moving D* OBB [range: 0.0..0.5]
    double dyn_claim_pad_m = 0.55;               // OBB pad when blocking D* points from DOGMa (m) [range: 0.2..1.0]

    // --- Ray carving & cell log-odds update ---
    float ray_carve_min_range_m = 4.0f;          // Min point range to carve free space along ray (m) [range: 2.0..8.0]
    float ray_carve_delta_lo = 0.14f;            // Log-odds subtracted per free-space ray sample [range: 0.05..0.30]
    double hit_lo_base = 1.45;                   // Base log-odds added per static point hit [range: 0.8..2.2]
    double hit_lo_snr_gain = 0.14;               // SNR scaling on hit log-odds update [range: 0.05..0.25]
    double hit_lo_min = 0.75;                    // Lower clamp on single-hit log-odds increment [clamp: 0.3..1.5]
    double hit_lo_max = 2.8;                     // Upper clamp on single-hit log-odds increment [clamp: 1.5..4.0]
    float log_odds_min = -3.0f;                  // Global cell log-odds lower clamp [clamp: -6.0..-1.0]
    float log_odds_max = 8.0f;                   // Global cell log-odds upper clamp [clamp: 5.0..12.0]
    double hits_max = 50.0;                      // Global cell hit-count upper clamp [clamp: 20.0..100.0]
    double stat_ema_alpha = 0.25;                // Cell running stats EMA alpha (SNR/var/micro-Dop) [range: 0.1..0.5]
    double z_min_weight = 0.05;                  // Ignore Z updates below this trust weight [range: 0.01..0.2]
    double z_w_sum_max = 20.0;                   // Upper clamp on accumulated Z trust weight [clamp: 10.0..50.0]

    // --- Semantic cell classification masks ---
    float occ_log_odds_min = 2.0f;               // Min log-odds for occupied cell classification [range: 1.2..3.5]
    float occ_hits_min = 2.2f;                   // Min hits for occupied cell classification [range: 1.5..4.0]
    double overhead_z_w_sum_min = 1.2;           // Min accumulated Z weight for overhead gantry check [range: 0.8..3.0]
    double foliage_micro_dop_ego_slope = 0.04;   // Speed scaling on foliage micro-Doppler threshold [range: 0.01..0.08]
    float foliage_alt_snr_max_db = 3.5f;         // Upper excess SNR for dual speckle+micro-Dop foliage [range: 1.0..6.0]

    // --- Static obstacle CCL & residual guardrail extraction (src/grid/static_tracker.cpp) ---
    int static_ccl_dy_rad = 2;                   // Longitudinal CCL radius in cells (+-1.0 m) [range: 1..4]
    int static_ccl_dx_rad = 1;                   // Lateral CCL radius in cells (+-0.5 m) [range: 1..3]
    double guardrail_min_span_y_m = 4.5;         // Min longitudinal span for residual guardrail (m) [range: 3.0..8.0]
    double guardrail_max_span_x_m = 2.6;         // Max lateral thickness for residual guardrail (m) [range: 1.5..4.0]
    double guardrail_min_abs_x_m = 2.2;          // Min |x| from boresight for residual guardrail (m) [range: 1.8..3.5]
    double guardrail_max_abs_x_m = 14.0;         // Max |x| from boresight for residual guardrail (m) [range: 8.0..20.0]
    double guardrail_ema_alpha = 0.25;           // Smoothing alpha for guardrail lateral lines [range: 0.1..0.5]

    // --- Two-tier safety gate for static obstacle detections ---
    double two_tier_lo_inpath = 2.0;             // Min peak log-odds for in-path obstacle (<=2.2m) [range: 1.5..3.0]
    double two_tier_lo_outer = 2.6;              // Min peak log-odds for outer obstacle (>2.2m) [range: 2.0..4.0]
    double open_road_max_dx_m = 7.5;             // Max lateral offset from centerline on open road (m) [range: 5.0..12.0]
    double single_cell_min_snr_db = -1.5;        // Drop outer 1-cell weak specks below this SNR (dB) [range: -4.0..2.0]
    double weak_bnd_max_snr_db = 6.8;            // Weak boundary speck SNR ceiling (dB) [range: 4.0..10.0]
    double weak_bnd_max_hits = 2.8;              // Weak boundary speck hits ceiling [range: 1.5..4.5]

    // --- World-anchored static track (S10001+) association & lifecycle ---
    double assoc_max_dist_m = 2.25;              // Max centroid match distance for S* association (m) [range: 1.2..3.5]
    double pos_ema_alpha = 0.50;                 // S* centroid position EMA alpha [range: 0.2..0.8]
    double size_ema_alpha = 0.30;                // S* bounding-box extent EMA alpha [range: 0.1..0.6]
    double snr_ema_alpha = 0.30;                 // S* excess SNR EMA alpha [range: 0.1..0.6]
    int32_t confirm_hits = 4;                    // Hits required to emit confirmed S* track [range: 2..8]
    int32_t max_miss_confirmed = 8;              // Max missed frames before dropping confirmed S* [range: 3..15]
    int32_t max_miss_tentative = 2;              // Max missed frames before dropping tentative S* [range: 1..4]
    int32_t max_miss_coast_emit = 4;             // Max missed frames while still emitting coasted S* [range: 1..8]
    double survive_max_abs_x_m = 7.5;            // Drop coasting S* outside this lateral limit (m) [range: 5.0..12.0]
    double survive_min_y_m = 1.0;                // Drop coasting S* closer than this range (m) [range: 0.5..2.0]

    // --- Cross-cell motion promotion (perpendicular zero-Doppler VRU -> D*) ---
    int32_t promo_min_age = 5;                   // Min S* age (frames) before checking lateral crawl [range: 3..10]
    int32_t promo_min_hits = 5;                  // Min S* hits before checking lateral crawl [range: 3..10]
    double promo_max_major_m = 3.0;              // Max major size to qualify as VRU (never cars) (m) [range: 1.8..4.0]
    double promo_max_match_dist_m = 0.85;        // Tight step gate for smooth VRU crawl (m) [range: 0.4..1.5]
    double promo_max_ego_spd_mps = 3.5;          // Only promote VRUs at slow/creep ego speed (m/s) [range: 2.0..6.0]
    double promo_min_y_m = 1.5;                  // Min range for VRU promotion (m) [range: 1.0..3.0]
    double promo_max_y_m = 22.0;                 // Max range for VRU promotion (m) [range: 12.0..35.0]
    double promo_max_d_center_m = 3.8;           // Max lateral distance from curved centerline (m) [range: 2.0..6.0]
    double promo_min_disp_x_m = 0.85;            // Min cumulative lateral displacement since birth (m) [range: 0.5..1.5]
    double promo_min_vx_mps = 0.70;              // Min estimated lateral crossing speed (m/s) [range: 0.4..1.2]
    double promo_lat_dom_ratio = 1.15;           // Require |disp_x| >= ratio * |disp_y| [range: 1.0..2.0]
    double promo_min_spd_mps = 0.75;             // Min total estimated crossing speed (m/s) [range: 0.4..1.2]
    double promo_max_spd_mps = 4.2;              // Max total estimated crossing speed (m/s) [range: 2.5..6.0]
};

// ---------------------------------------------------------------------------
// Stage 2A-2 & 2C: Scene Structure Classifier, Road Corridor & Free-Space
// ---------------------------------------------------------------------------
struct SceneAnalyzerTuning {
    // --- Curvature-predicted ego centerline (src/scene/road_corridor.cpp) ---
    double curv_min_ego_spd_mps = 2.0;           // Min ego speed to update road curvature kappa (m/s) [range: 1.0..4.0]
    double curv_min_yaw_radps = 0.04;            // Min |yaw_rate| to update curvature kappa (rad/s) [range: 0.02..0.10]
    double curv_max_abs_kappa = 0.015;           // Max curvature clamp |1/R| (1/m) [clamp: 0.005..0.03]
    double curv_ema_alpha = 0.15;                // Curvature EMA smoothing alpha [range: 0.05..0.35]
    double curv_decay = 0.78;                    // Curvature decay when straight/stopped [range: 0.5..0.95]
    double curv_zero_eps = 1e-4;                 // Snap tiny residual kappa below this to 0.0 [clamp: > 0]
    double curv_denom_min_spd_mps = 4.5;         // Speed floor in yaw_rate/v denominator (m/s) [range: 2.5..8.0]

    // --- Behind-structure radial shadow sampler ---
    double behind_free_radii_m[5] = {1.5, 2.0, 2.5, 3.0, 3.5}; // Radial offsets behind corner (m)
    float behind_free_lo_thresh = -0.15f;        // Log-odds below this counts as free space [range: -0.5..0.0]

    // --- Structure Classifier (src/scene/structure_classifier.cpp) ---
    int step2a_ccl_dy_rad = 2;                   // Step 2A isotropic CCL longitudinal radius (cells) [range: 1..4]
    int step2a_ccl_dx_rad = 2;                   // Step 2A isotropic CCL lateral radius (cells) [range: 1..4]
    int32_t step2a_min_cells = 4;                // Min cells for Step 2A building/wall candidate [range: 3..8]
    double wake_guard_max_abs_x_m = 4.0;         // Max |x| for crossing-pedestrian wake veto (m) [range: 2.0..6.0]
    double wake_guard_min_ang_deg = 55.0;        // Min angle to road tangent for wake veto (deg) [range: 40.0..75.0]
    double wake_guard_max_hits = 3.0;            // Max mean hits for crossing-pedestrian wake veto [range: 1.5..5.0]

    double bldg_min_d_center_m = 2.5;            // Min distance from centerline for BUILDING (m) [range: 2.0..4.0]
    double bldg_min_l_min_m = 2.4;               // Min minor extent for area-based BUILDING (m) [range: 1.8..3.5]
    double bldg_min_area_m2 = 8.5;               // Min area for BUILDING classification (m^2) [range: 5.0..15.0]
    double bldg_alt_l_maj_m = 4.5;               // Alt major extent for BUILDING classification (m) [range: 3.0..7.0]
    double bldg_alt_l_min_m = 2.6;               // Alt minor extent for BUILDING classification (m) [range: 2.0..4.0]

    double wall_min_d_center_m = 2.3;            // Min distance from centerline for WALL (m) [range: 1.8..3.5]
    double wall_min_l_maj_m = 5.5;               // Min major extent for elongated WALL (m) [range: 3.5..8.0]
    double wall_min_eig_ratio = 4.5;             // Min PCA elongation ratio l1/l2 for WALL [range: 2.5..8.0]
    double wall_alt_l_maj_m = 7.5;               // Alt major extent for long WALL (m) [range: 5.0..12.0]
    double wall_alt_max_l_min_m = 2.5;           // Alt max minor thickness for long WALL (m) [range: 1.5..4.0]

    double col_band_max_abs_x_m = 16.0;          // Max |x| for longitudinal column-band wall scan (m) [range: 10.0..25.0]
    int32_t col_band_min_hits = 4;               // Min hits in 3-col window for column-band wall [range: 3..8]
    double col_band_min_span_y_m = 6.5;          // Min Y span for column-band wall (m) [range: 4.0..10.0]

    int32_t corner_min_cells = 2;                // Min cells for building-corner absorption [range: 2..5]
    double corner_neighbor_radius_m = 3.5;       // Search radius around existing wall/bldg (m) [range: 2.0..6.0]
    double corner_min_d_center_m = 3.8;          // Min distance from centerline for corner absorb (m) [range: 2.5..5.5]
    double corner_min_hits = 2.4;                // Min mean hits for corner absorption [range: 1.5..4.0]
    double corner_max_behind_free_frac = 0.25;   // Max free-space fraction behind solid shadow [range: 0.1..0.45]

    double pole_mid_range_start_m = 12.0;        // Range switching near->mid pole rescue thresholds (m) [range: 8.0..18.0]
    float pole_near_snr_min_db = 6.8f;           // Near (<12m) pole min excess SNR (dB) [range: 4.5..10.0]
    float pole_near_lo_min = 5.2f;               // Near (<12m) pole min log-odds [range: 3.5..7.0]
    float pole_mid_snr_min_db = 7.5f;            // Mid (>=12m) pole min excess SNR (dB) [range: 5.0..11.0]
    float pole_mid_lo_min = 3.8f;                // Mid (>=12m) pole min log-odds [range: 2.5..6.0]
    float pole_snr_var_max_db2 = 45.0f;          // Max SNR variance for solid metallic pole (dB^2) [range: 20.0..80.0]
    double pole_local_contrast_min_db = 2.8;     // Required peak SNR above wall neighbors (dB) [range: 1.5..6.0]
    int pole_compact_y_rad = 3;                  // Longitudinal window (+-1.5m) for pole compactness [range: 2..5]
    int pole_compact_x_rad = 2;                  // Lateral window (+-1.0m) for pole compactness [range: 1..3]
    int pole_compact_max_cnt = 2;                // Max bright cells in compactness window [range: 1..4]
    int pole_wide_body_min_cells = 3;            // Adjacent non-wall cells >= this vetoes car corner [range: 2..6]
    int pole_wall_nbr_y_rad = 5;                 // Longitudinal window (+-2.5m) for wall contrast [range: 3..8]
    int pole_wall_nbr_x_rad = 1;                 // Lateral window (+-0.5m) for wall contrast [range: 1..3]
    int pole_body_y_rad = 3;                     // Longitudinal window (+-1.5m) for attached body check [range: 2..5]

    double foliage_min_d_center_m = 2.3;         // Min distance from centerline for FOLIAGE_CURB (m) [range: 1.8..3.5]
    float foliage_min_lo = 1.2f;                 // Min log-odds for sparse foliage cell [range: 0.8..2.5]
    float foliage_min_hits = 1.2f;               // Min hits for sparse foliage cell [range: 0.8..2.5]
    float foliage_max_solid_hits = 3.1f;         // Solid masonry walls above this never become foliage [range: 2.5..4.5]
    float foliage_max_snr_db = 4.5f;             // Max excess SNR for foliage candidate (dB) [range: 2.0..7.0]
    int foliage_ccl_dy_rad = 4;                  // Longitudinal bridge (2.0m) for sparse trees [range: 2..6]
    int foliage_ccl_dx_rad = 3;                  // Lateral bridge (1.5m) for sparse branches [range: 1..5]
    int32_t foliage_min_cells = 3;               // Min cells for FOLIAGE_CURB cluster [range: 2..6]
    double foliage_min_span_y_m = 2.5;           // Min Y span for FOLIAGE_CURB cluster (m) [range: 1.5..5.0]
    int32_t foliage_fallback_min_cells = 6;      // Emit FOLIAGE_CURB even if span_y < min_span [range: 4..12]

    double sid_assoc_max_dist_m = 4.5;           // Max centroid match distance for W*/B*/F* IDs (m) [range: 2.0..8.0]
    int32_t bldg_emit_min_cells = 4;             // Min cells to emit BUILDING box [range: 3..8]
    int wall_ccl_dy_rad = 4;                     // Wall CCL longitudinal bridge (+-2.0m) [range: 2..6]
    int wall_ccl_dx_rad = 2;                     // Wall CCL lateral bridge (+-1.0m) [range: 1..4]
    int32_t wall_emit_min_cells = 3;             // Min cells to emit WALL box [range: 2..6]
    double wall_nms_max_dx_cells = 3.0;          // Lateral proximity (cells) for parallel-wall NMS [range: 1.5..6.0]
    int32_t wall_nms_dy_pad_cells = 5;           // Longitudinal overlap pad (cells) for wall NMS [range: 2..10]
    int pole_ccl_rad = 1;                        // CCL radius (cells) merging cells of one pole [range: 1..2]
    int32_t road_obj_min_cells = 4;              // Min cells to emit HARD_GUARD / ROAD_OBJECT [range: 2..8]
    float obb_overlap_pad_m = 0.25f;             // Pad (m) for structure OBB overlap dedup [range: 0.0..0.6]
    float obb_major_probe_frac = 0.35f;          // Fractional major-axis endpoint probe [range: 0.2..0.5]

    // --- Dynamic road corridor ray-cast & smoothing (src/scene/road_corridor.cpp) ---
    float raycast_barrier_lo = 2.8f;             // Log-odds for generic mature barrier in ray-cast [range: 2.0..4.0]
    float raycast_barrier_hits = 3.0f;           // Hits for generic mature barrier in ray-cast [range: 2.0..5.0]
    double raycast_max_abs_x_m = 18.0;           // Max outward ray-cast distance from centerline (m) [range: 10.0..25.0]
    double raycast_pull_in_alpha = 0.55;         // Fast EMA alpha when wall moves closer [range: 0.3..0.8]
    double raycast_widen_alpha = 0.25;           // Gentler EMA alpha when corridor widens [range: 0.1..0.5]
    int32_t raycast_miss_open_frames = 3;        // Missed frames before side wall clears at alley [range: 2..6]
    float zone_band_outer_m = 1.2f;              // ZONE_ROAD_BOUNDARY thickness outside wall (m) [range: 0.5..2.5]
    float zone_band_inner_m = 1.0f;              // ZONE_ROAD_BOUNDARY thickness inside wall (m) [range: 0.5..2.0]
    int corridor_width_max_y_bin = 45;           // Max longitudinal bin for median corridor width [range: 25..60]
    double corridor_min_half_width_m = 2.2;      // Min clamped corridor half-width (m) [clamp: 1.5..3.5]
    double corridor_max_half_width_m = 10.0;     // Max clamped corridor half-width (m) [clamp: 6.0..15.0]
    double corridor_ema_alpha = 0.20;            // Smoothing alpha for left/right width EMA [range: 0.05..0.4]
    double corridor_width_init_m = 5.0;          // Initial left/right corridor half-width seed (m) [range: 3.0..8.0]

    // --- Stage 2C: Smart obstacle-carved drivable free-space envelope ---
    double freespace_ego_half_w_m = 0.85;        // Half-width of center ego tube (1.70 m total) [range: 0.65..1.2]
    double freespace_min_pass_w_m = 1.70;        // Min passable gap before SQUEEZE truncation (m) [range: 1.4..2.5]
    double freespace_max_horizon_m = 55.0;       // Max drivable free-space lookahead horizon (m) [clamp: 30.0..60.0]
    double freespace_default_half_w_m = 4.5;     // Fallback half-width with no side walls (m) [range: 3.0..7.0]
    double freespace_edge_max_abs_m = 9.5;       // Max corridor half-width clamp (m) [clamp: 5.0..15.0]
    double freespace_speed_horizon_base_m = 22.0;// Base lookahead at 0 m/s (m) [range: 15.0..30.0]
    double freespace_speed_horizon_gain = 2.6;   // Extra lookahead per m/s ego speed (s) [range: 1.5..4.0]
    double freespace_min_horizon_m = 18.0;       // Min open-road horizon clamp (m) [clamp: 10.0..25.0]
    double freespace_vis_pad_m = 4.0;            // Margin added to P92 forward visibility reach (m) [range: 0.0..8.0]
    float freespace_solid_occ_lo = 2.6f;         // Min log-odds for frontal blocker scan [range: 2.0..4.0]
    float freespace_solid_occ_hits = 2.5f;       // Min hits for frontal blocker scan [range: 1.5..4.0]
    double freespace_side_wall_scan_m = 2.2;     // Lateral band for close side-wall carving (m) [range: 1.5..3.5]
    double freespace_track_lon_pad_near_m = 0.7; // Near-bumper pad for track truncation (m) [range: 0.3..1.5]
    double freespace_track_lon_pad_far_m = 0.5;  // Far-bumper pad for shoulder carving (m) [range: 0.2..1.2]
    double freespace_track_lat_pad_m = 0.35;     // Lateral clearance pad around track OBB (m) [range: 0.15..0.8]
    double freespace_taper_in_m = 2.0;           // Ramp-in distance for shoulder carving (m) [range: 1.0..4.0]
    double freespace_taper_out_m = 1.5;          // Ramp-out distance for shoulder carving (m) [range: 0.5..3.0]
    double freespace_squeeze_back_m = 0.8;       // Back-off distance before squeeze point (m) [range: 0.3..1.5]
    double freespace_init_len_m = 30.0;          // Initial smoothed drivable length on reset (m) [range: 15.0..50.0]
    double freespace_shrink_alpha = 0.65;        // Fast EMA alpha when obstacle appears ahead [range: 0.4..0.9]
    double freespace_expand_alpha = 0.18;        // Smooth EMA alpha when forward path clears [range: 0.05..0.4]
};

// ---------------------------------------------------------------------------
// Stage 2B-2: Strictly 2D Sensor-Native Polar + Doppler DBSCAN
// ---------------------------------------------------------------------------
struct PolarDbscanTuning {
    double eps_r_m = 2.0;                        // Range neighborhood radius (m) [range: 1.0..3.5]
    double min_az_deg = 4.5;                     // Minimum angular neighborhood floor (deg) [range: 2.5..8.0]
    double veh_width_m = 2.3;                    // Width for adaptive eps_theta(R) = atan2(W, R) (m) [range: 1.5..3.5]
    double eps_vr_mps = 1.35;                    // World radial Doppler neighborhood radius (m/s) [range: 0.8..2.5]
    int32_t min_pts = 2;                         // Min cluster size (median >15m cars = 2 pts) [clamp: 2..5]
    bool allow_single_pt_far_birth = true;       // Enable 1-pt birth for isolated fast far targets [bool]
    double single_pt_min_range_m = 18.0;         // Min range for 1-pt far birth (m) [range: 12.0..30.0]
    double single_pt_min_excess_snr_db = 0.0;    // Min excess SNR for 1-pt far birth (dB) [range: -2.0..5.0]
    double single_pt_min_abs_wvr_mps = 1.6;      // Min |world_vr| for 1-pt far birth (m/s) [range: 1.0..3.0]
    double single_pt_max_abs_x_m = 8.5;          // Max lateral offset for 1-pt far birth (m) [range: 4.0..12.0]
};

// ---------------------------------------------------------------------------
// Stage 2B-1: 6D 2-Model CV/CA IMM-EKF Linear Algebra
// ---------------------------------------------------------------------------
struct ImmEkfTuning {
    // --- Markov transition matrix [[CV->CV, CV->CA], [CA->CV, CA->CA]] ---
    double pi_cv_to_cv = 0.94;                   // Probability of staying in CV model [clamp: 0.5..0.99]
    double pi_ca_to_ca = 0.90;                   // Probability of staying in CA model [clamp: 0.5..0.99]

    // --- Model 0: Constant Velocity (CV) ---
    double cv_accel_decay = 0.4;                 // Acceleration damping per step in CV [clamp: 0.0..0.8]
    double cv_sa_lat = 0.55;                     // Lateral accel process noise sigma (m/s^2) [range: 0.2..1.5]
    double cv_sa_lon = 1.20;                     // Longitudinal accel process noise sigma (m/s^2) [range: 0.5..3.0]
    double cv_g_accel = 0.2;                     // Acceleration coupling weight in CV G vector [range: 0.0..0.5]

    // --- Model 1: Constant Acceleration (CA) ---
    double ca_accel_decay = 0.92;                // Acceleration persistence per step in CA [clamp: 0.7..1.0]
    double ca_sj_lat = 0.65;                     // Lateral jerk process noise sigma (m/s^3) [range: 0.2..2.0]
    double ca_sj_lon = 1.80;                     // Longitudinal jerk process noise sigma (m/s^3) [range: 0.8..4.0]

    // --- Initialization & mode clamping ---
    double init_p0_diag[6] = {0.7, 0.7, 2.5, 2.0, 1.0, 1.8}; // Initial 6D diag [px,py,vx,vy,ax,ay]
    double init_mu_cv = 0.65;                    // Initial CV mode probability at track birth [clamp: 0.1..0.9]
    double init_mu_ca = 0.35;                    // Initial CA mode probability at track birth [clamp: 0.1..0.9]
    double mu_min = 0.02;                        // Lower clamp preventing mode extinction [clamp: 0.005..0.1]
    double mu_max = 0.98;                        // Upper clamp preventing mode lock-in [clamp: 0.90..0.995]

    // --- Single-hit lateral velocity spike clamp ---
    int32_t early_hits_thresh = 5;               // Hits <= this (or 1-pt update) use tighter dvx clamp [range: 3..8]
    double max_dvx_early_or_1pt = 1.35;          // Max single-step |dvx| on young/1-pt tracks (m/s) [range: 0.8..2.5]
    double max_dvx_mature = 2.6;                 // Max single-step |dvx| on mature multi-pt tracks (m/s) [range: 1.5..4.5]
    double clamped_ax_lim = 2.5;                 // Clamp lateral accel ax when dvx spike is capped [clamp: 1.0..5.0]
};

// ---------------------------------------------------------------------------
// Stage 2B: GTRACK Manager, Lifecycle & DOGMa Static Arbitration
// ---------------------------------------------------------------------------
struct GtrackTuning {
    // --- Polar Mahalanobis point-to-track allocation ---
    double alloc_min_range_m = 0.5;              // Skip allocation below this range (m) [range: 0.2..1.5]
    double alloc_max_range_m = 110.0;            // Skip allocation beyond this range (m) [range: 80.0..150.0]
    double alloc_vr_var_pad = 0.35;              // Extra Doppler variance in gate (m/s)^2 [range: 0.1..0.8]
    double chi2_lim_confirmed = 16.0;            // 3-DOF chi-squared gate (confirmed/coasted) [range: 10.0..25.0]
    double chi2_lim_tentative = 10.5;            // 3-DOF chi-squared gate (tentative) [range: 6.0..16.0]
    double max_dr_confirmed_m = 3.8;             // Hard range gate (confirmed) (m) [range: 2.0..6.0]
    double max_dr_tentative_m = 2.6;             // Hard range gate (tentative) (m) [range: 1.5..4.0]
    double max_dth_min_deg = 5.0;                // Min hard azimuth gate floor (deg) [range: 3.0..10.0]
    double max_dth_lat_confirmed_m = 2.2;        // Lateral width for range-adaptive az gate (conf) (m) [range: 1.2..3.5]
    double max_dth_lat_tentative_m = 1.5;        // Lateral width for range-adaptive az gate (tent) (m) [range: 0.8..2.5]
    double max_dvr_confirmed_mps = 2.8;          // Hard Doppler gate (confirmed) (m/s) [range: 1.5..5.0]
    double max_dvr_tentative_mps = 2.0;          // Hard Doppler gate (tentative) (m/s) [range: 1.0..3.5]
    double tentative_priority_bias = 2.5;        // Cost penalty so confirmed tracks win contested pts [range: 0.5..6.0]

    // --- Zero-Doppler crossing VRU fallback (slow ego <= 4.0 m/s in ZONE_DRIVABLE_ROAD) ---
    double zd_max_ego_spd_mps = 4.0;             // Max ego speed for zero-Doppler VRU fallback (m/s) [range: 2.0..6.0]
    double zd_max_abs_x_m = 8.0;                 // Max lateral offset for VRU fallback (m) [range: 4.0..12.0]
    double zd_min_y_m = 0.8;                     // Min range for VRU fallback (m) [range: 0.5..2.0]
    double zd_max_y_m = 35.0;                    // Max range for VRU fallback (m) [range: 15.0..45.0]
    double zd_assoc_radius_m = 1.25;             // Spatial capture radius for VRU fallback pts (m) [range: 0.6..2.0]

    // --- Measurement covariance & extent EMA ---
    double disp_var_weight = 0.35;               // Weight on intra-cluster spread in R_eff [range: 0.1..0.8]
    double snr_ema_alpha = 0.30;                 // Track excess SNR EMA alpha [range: 0.1..0.6]
    double extent_ema_alpha = 0.20;              // Track major/minor extent EMA alpha [range: 0.1..0.5]
    double extent_ori_min_spd_mps = 0.8;         // Min world speed to align box orientation (m/s) [range: 0.4..1.5]

    // --- Range-rate (dR/dt) vs Doppler consistency & Angle-FFT sidelobe rejection ---
    int32_t dop_cons_max_gap_steps = 3;          // Max missed steps to integrate dR vs vr*dt [range: 1..5]
    double dop_cons_min_dur_s = 0.09;            // Min integrated duration before evaluating err (s) [range: 0.05..0.25]
    int32_t dop_cons_min_hits = 3;               // Min hits before evaluating err [range: 2..5]
    double dop_kill_min_dur_s = 0.45;            // Min duration for universal dR/dt mismatch kill (s) [range: 0.25..0.8]
    int32_t dop_kill_min_hits = 6;               // Min hits for universal dR/dt mismatch kill [range: 4..10]
    double dop_kill_min_abs_vdop_mps = 1.5;      // Only apply universal kill when |v_dop| > this [range: 0.8..3.0]
    double dop_kill_abs_err_mps = 2.8;           // Absolute |v_geom - v_dop| kill threshold (m/s) [range: 1.8..4.5]
    double dop_kill_rel_err = 0.55;              // Relative error fraction |v_geom-v_dop|/|v_dop| [range: 0.35..0.8]
    double sidelobe_min_abs_az_deg = 20.0;       // Min |az| for 8-ant angle-FFT wall sidelobe check [range: 15.0..30.0]
    double sidelobe_min_ego_spd_mps = 2.5;       // Min ego speed for wall sidelobe ghost check (m/s) [range: 1.5..4.0]
    double sidelobe_max_vdop_mps = -0.5;         // Sidelobe ghosts appear approaching (v_dop < this) [range: -1.5..0.0]
    double sidelobe_d_sins[3] = {0.375, 0.625, 0.28}; // 8-antenna FFT sidelobe sin(theta) shifts
    double sidelobe_vr_tol_min_mps = 1.1;        // Min Doppler match tolerance to aliased wall ray [range: 0.6..2.0]
    double sidelobe_vr_tol_rel = 0.35;           // Relative Doppler tolerance to aliased wall ray [range: 0.2..0.5]
    double sidelobe_rate_err_mps = 1.10;         // Rate error floor to suspect FFT sidelobe (m/s) [range: 0.6..2.0]
    double sidelobe_geom_ratio = 0.55;           // Suspect sidelobe if |v_geom| <= ratio * |v_dop| [range: 0.3..0.8]
    int32_t sidelobe_kill_min_hits = 5;          // Min hits before killing suspected FFT sidelobe [range: 3..8]
    double sidelobe_kill_min_dur_s = 0.25;       // Min duration before killing suspected FFT sidelobe [range: 0.15..0.5]

    // --- Bayesian existence & confirmation lifecycle ---
    double exist_hit_base = 0.85;                // Base log-odds existence boost per hit [range: 0.4..1.5]
    double exist_nis_thresh = 9.0;               // 3-DOF NIS cutoff for good vs poor bonus [range: 6.0..12.0]
    double exist_nis_good_bonus = 0.55;          // Log-odds bonus when NIS < threshold [range: 0.2..1.0]
    double exist_nis_poor_bonus = 0.25;          // Log-odds bonus when NIS >= threshold [range: 0.0..0.5]
    double exist_snr_gain = 0.12;                // Log-odds scaling per dB of excess SNR [range: 0.05..0.25]
    double exist_snr_min = -0.35;                // Lower clamp on SNR existence bonus [clamp: -0.8..0.0]
    double exist_snr_max = 0.55;                 // Upper clamp on SNR existence bonus [clamp: 0.2..1.0]
    double exist_lo_max = 6.0;                   // Log-odds existence upper clamp (P ~ 0.9975) [clamp: 4.0..10.0]
    double exist_lo_min = -5.0;                  // Log-odds existence lower clamp (P ~ 0.0067) [clamp: -8.0..-2.0]
    double exist_miss_decay_confirmed = 0.36;    // Log-odds decay per miss (confirmed/coasted) [range: 0.15..0.7]
    double exist_miss_decay_tentative = 0.95;    // Log-odds decay per miss (tentative) [range: 0.5..1.5]

    double conf_disp_rate_ratio = 0.24;          // Min (disp/elapsed) / min(world_spd, 16) [range: 0.12..0.45]
    double conf_disp_override_m = 1.8;           // Unconditional displacement override (m) [range: 1.0..3.0]
    int32_t conf_min_hits_boundary = 4;          // Hits to confirm on ZONE_ROAD_BOUNDARY [range: 3..10]
    int32_t conf_min_hits_suspect = 6;           // Hits when sidelobe suspected / high rate_err [range: 4..10]
    int32_t conf_min_hits_normal = 3;            // Standard hits to confirm open-road track [range: 2..6]
    int32_t conf_fast_hits = 2;                  // Fast-track confirmation hits on clean open road [range: 2..5]
    double conf_fast_disp_m = 1.0;               // Min displacement for fast-track (m) [range: 0.6..2.0]
    int32_t conf_fast_dense_hits = 2;            // Fast-track hits when cluster has > conf_fast_dense_min_pts points [range: 2..4]
    int32_t conf_fast_dense_min_pts = 4;         // Strict '>' point-count threshold (>4 means >=5 pts) for 2-hit fast confirm [range: 3..8]
    double conf_fast_dense_disp_m = 0.20;        // Min displacement for 2-hit dense (>4 pts) fast confirm (m) [range: 0.1..0.6]
    double conf_disp_req_boundary_m = 0.80;      // Min displacement on road boundary (m) [range: 0.4..2.0]
    double conf_disp_req_normal_m = 0.45;        // Min displacement on open road (m) [range: 0.2..1.0]
    double conf_rate_err_strict_mps = 1.35;      // Rate error forcing suspect hit count (m/s) [range: 0.8..2.2]
    double conf_lat_vx_normal_mps = 2.2;         // Max |vx_w| for immediate lateral confirmation [range: 1.2..3.5]
    double conf_lat_vx_high_mps = 6.5;           // Max |vx_w| even after extra hits/duration [range: 4.0..10.0]
    int32_t conf_lat_vx_high_hits = 5;           // Required hits for high-|vx| crossing vehicle [range: 3..8]
    double conf_lat_vx_high_dur_s = 0.25;        // Required Doppler consistency dur for high-|vx| [range: 0.15..0.5]
    double conf_min_p_exist = 0.74;              // Min Bayesian existence prob to confirm [clamp: 0.5..0.9]

    // --- Promoted crossing & stationary-clutter pruners ---
    int32_t promo_no_dyn_kill_streak = 8;        // Kill promoted VRU with no MOTION_DYNAMIC hits [range: 4..15]
    double promo_no_dyn_max_spd_mps = 0.55;      // Speed ceiling for promoted no-dyn kill (m/s) [range: 0.3..1.0]
    int32_t promo_stall_age = 10;                // Age at which stalled promoted VRU is killed [range: 6..20]
    double promo_stall_max_disp_m = 0.85;        // Min displacement by promo_stall_age (m) [range: 0.4..1.5]
    double stat_prune_spd_mps = 0.65;            // Speed below this increments stationary_streak [range: 0.3..1.0]
    int32_t stat_prune_streak_promo = 45;        // Stationary streak to prune promoted crossing [range: 25..70]
    int32_t stat_prune_streak_normal = 35;       // Stationary streak to prune outer-clutter D* [range: 20..60]
    double stat_prune_outer_abs_x_m = 1.8;       // Min |x| for outer foliage stationary prune (m) [range: 1.2..3.0]
    double stat_prune_outer_max_snr_db = 4.0;    // Max excess SNR for outer foliage prune (dB) [range: 1.0..8.0]
    double handoff_stop_spd_mps = 0.35;          // Speed below this hands stopped car D* -> S* [range: 0.2..0.6]
    int32_t handoff_stop_streak = 45;            // Stopped frames (~2.25s) before D* -> S* handoff [range: 25..80]

    // --- Coasting, termination & track merging ---
    double tent_far_range_m = 22.0;              // Range above which tentative gets extra miss tol [range: 15.0..30.0]
    int32_t tent_max_miss_far = 3;               // Max misses for far tentative tracks [range: 2..5]
    int32_t tent_max_miss_near = 2;              // Max misses for near tentative tracks [range: 1..4]
    double tent_min_p_exist = 0.18;              // Kill tentative if existence prob < this [clamp: 0.05..0.4]
    int32_t tent_stall_age = 10;                 // Age to kill stalled tentative track [range: 6..20]
    double tent_stall_max_disp_m = 0.45;         // Min displacement by tent_stall_age (m) [range: 0.2..1.0]
    double coast_vx_decay = 0.80;                // Lateral velocity decay per coasted miss [clamp: 0.5..0.95]
    double coast_ax_decay = 0.50;                // Lateral accel decay per coasted miss [clamp: 0.2..0.8]
    double coast_ay_decay = 0.70;                // Longitudinal accel decay per coasted miss [clamp: 0.3..0.9]
    int32_t coast_max_miss_lat_cross = 5;        // Max coast misses for near lateral-crossing [range: 2..10]
    int32_t coast_max_miss_normal = 12;          // Max coast misses for mature road-aligned [range: 6..20]
    double coast_min_p_exist = 0.14;             // Kill coasted if existence prob < this [clamp: 0.05..0.3]
    int32_t coast_emit_miss_lat_cross = 1;       // Max misses to still emit near lateral-crossing [range: 0..3]
    int32_t coast_emit_miss_young = 2;           // Max misses to still emit young track (<7 hits) [range: 1..4]
    int32_t coast_emit_miss_mature = 8;          // Max misses to still emit mature track (>=7 hits) [range: 3..12]
    int32_t coast_young_hits_thresh = 7;         // Hits separating young vs mature coast emit [range: 4..12]
    double coast_lat_cross_max_y_m = 24.0;       // Range ceiling for lateral-crossing coast guard [range: 15.0..35.0]
    double coast_lat_cross_min_vx_mps = 1.8;     // |vx_w| floor for lateral-crossing coast guard [range: 1.0..3.0]
    double fov_min_y_m = 0.5;                    // Kill coasted track closer than this (m) [range: 0.0..1.5]
    double fov_max_y_m = 105.0;                  // Kill coasted track beyond this (m) [range: 80.0..130.0]
    double fov_max_abs_x_m = 55.0;               // Kill coasted track outside this lateral bound [range: 35.0..80.0]
    double merge_max_dpos_m = 2.2;               // Position gap below which two D* tracks merge [range: 1.2..3.5]
    double merge_max_dvel_mps = 2.2;             // Velocity gap below which two D* tracks merge [range: 1.0..4.0]

    // --- Unallocated cluster birth & static dominance arbitration (src/tracking/static_arbitration.cpp) ---
    double birth_min_y_m = 1.5;                  // Min cluster range for new D* track birth (m) [range: 0.8..3.0]
    double birth_max_y_m = 95.0;                 // Max cluster range for new D* track birth (m) [range: 70.0..115.0]
    double birth_max_abs_x_m = 16.0;             // Max cluster |x| for new D* track birth (m) [range: 10.0..25.0]
    double birth_outer_abs_x_m = 9.0;            // Beyond |x|, require >=2 pts and ex_snr >= 0 [range: 6.0..14.0]
    double birth_prox_supp_m = 2.2;              // Suppress new D* birth near active D* (m) [range: 1.2..3.5]
    double promo_prox_supp_m = 2.0;              // Suppress S*->D* promotion near active D* (m) [range: 1.0..3.0]

    float arb_occ_lo_min = 3.0f;                 // Mature DOGMa cell log-odds for overlap level 1 [range: 2.0..4.5]
    float arb_occ_hits_min = 3.5f;               // Mature DOGMa cell hits for overlap level 1 [range: 2.0..5.0]
    double arb_pole_radius_m = 1.25;             // Exclusion radius around POLE_EXEMPT (m) [range: 0.8..2.0]
    double arb_struct_pad_m = 0.25;              // Tight OBB pad around WALL/BUILDING/FOLIAGE_CURB (m) [range: 0.1..1.0]
    double arb_road_obj_pad_m = 0.35;            // OBB pad around HARD_GUARD/ROAD_OBJECT/S* (m) [range: 0.2..1.0]
    int32_t arb_static_min_hits = 4;             // Min S* hits to trigger static overlap level 1 [range: 2..6]
    double arb_static_min_half_maj_m = 1.2;      // Min S* half-radius floor for overlap check (m) [range: 0.8..2.0]
    int32_t arb_birth_ov2_min_pts = 2;           // Min pts to allow D* birth on ov==2 structure [range: 2..4]
    double arb_birth_ov2_min_wvr_mps = 1.4;      // Min |world_vr| for D* birth on ov==2 (m/s) [range: 1.0..4.0]
    double arb_birth_ov2_min_snr_db = 0.0;       // Min excess SNR for D* birth on ov==2 (dB) [range: -2.0..4.0]
    int32_t arb_birth_ov1_min_pts = 2;           // Min pts to allow D* birth on ov==1 static obj [range: 2..4]
    double arb_birth_ov1_min_wvr_mps = 1.2;      // Min |world_vr| for D* birth on ov==1 (m/s) [range: 0.8..3.5]
    double arb_prune_ov2_min_spd_mps = 1.0;      // Prune D* on ov==2 below this world speed [range: 0.7..3.0]
    int32_t arb_prune_ov2_early_hits = 5;        // Young-track hit ceiling for stricter ov==2 prune [range: 3..10]
    double arb_prune_ov2_early_spd_mps = 1.6;    // Prune young D* on ov==2 below this speed (m/s) [range: 1.0..5.0]
    int32_t arb_prune_ov2_stall_age = 6;         // Age to check stalled disp on ov==2 [range: 4..10]
    double arb_prune_ov2_stall_disp_m = 0.9;     // Min displacement on ov==2 by stall age (m) [range: 0.5..2.0]
    double arb_prune_ov1_promo_spd_mps = 0.50;   // Prune stalled promoted VRU on ov==1 below speed [range: 0.2..1.0]
    int32_t arb_prune_ov1_promo_hits = 6;        // Min hits before pruning stalled promoted VRU [range: 4..10]
    double arb_prune_ov1_min_spd_mps = 0.90;     // Prune D* on ov==1 below this world speed [range: 0.6..2.5]
    int32_t arb_prune_ov1_early_hits = 4;        // Young-track hit ceiling for stricter ov==1 prune [range: 2..8]
    double arb_prune_ov1_early_spd_mps = 1.3;    // Prune young D* on ov==1 below this speed (m/s) [range: 0.9..3.5]
    int32_t arb_prune_ov1_stall_age = 6;         // Age to check stalled disp on ov==1 [range: 4..10]
    double arb_prune_ov1_stall_disp_m = 0.80;    // Min displacement on ov==1 by stall age (m) [range: 0.4..2.0]

    // --- Track classification hint ---
    double vehicle_min_major_m = 2.2;            // Major extent >= this -> VEHICLE vs VRU (m) [range: 1.6..3.0]
    double vehicle_min_excess_snr_db = 1.5;      // Or excess SNR >= this -> VEHICLE vs VRU (dB) [range: 0.0..4.0]
};

// ---------------------------------------------------------------------------
// Stage 2D: Semantic Track Promotion & ADAS Relevance Gate
// ---------------------------------------------------------------------------
struct TrackPromoterTuning {
    float z_trust_min = 0.35f;                   // Min point z_trust_weight for median Z estimate [range: 0.1..0.6]
    double dyn_obb_veto_pad_m = 0.45;            // OBB pad around D* to veto overlapping S* (m) [range: 0.2..1.0]
    double hard_guard_match_pad_m = 0.45;        // OBB pad keeping S* inside HARD_GUARD exempt (m) [range: 0.2..1.0]
    double veto_struct_pad_m = 0.50;             // OBB pad around FOLIAGE/outer WALL to veto S* [range: 0.2..1.0]
    double guard_consolidate_pad_m = 0.60;       // OBB pad merging S* fragments into 1 HARD_GUARD [range: 0.3..1.2]
    double prom_owner_pad_m = 0.55;              // OBB pad skipping promotion if owned by D*/S* [range: 0.2..1.0]
    double prom_emit_overlap_pad_m = 0.45;       // OBB pad blocking overlapping P20001+ emission [range: 0.2..1.0]

    double pole_match_dist_m = 1.25;             // Max dist from S* to POLE_EXEMPT for POLE (m) [range: 0.8..2.0]
    double pole_max_size_m = 1.8;                // Max S* extent to qualify as POLE (m) [range: 1.2..2.5]
    float pole_min_snr_db = 4.5f;                // Min S* excess SNR for metallic POLE (dB) [range: 2.0..8.0]
    double parked_min_maj_m = 2.8;               // Min major extent for PARKED_VEHICLE (m) [range: 2.2..3.5]
    double parked_max_maj_m = 9.5;               // Max major extent for PARKED_VEHICLE (m) [range: 6.0..14.0]
    double parked_min_min_m = 1.2;               // Min minor extent for PARKED_VEHICLE (m) [range: 0.8..1.8]
    double parked_min_area_m2 = 3.5;             // Min box area for PARKED_VEHICLE (m^2) [range: 2.0..6.0]
    float parked_min_snr_db = 3.0f;              // Min S* excess SNR for PARKED_VEHICLE (dB) [range: 1.0..6.0]
    double hard_guard_cls_dist_m = 1.6;          // Dist to HARD_GUARD for elevated conf (m) [range: 1.0..2.5]

    float prom_min_cy_m = 1.0f;                  // Min centroid Y for structure promotion (m) [range: 0.5..3.0]
    float prom_max_cy_m = 75.0f;                 // Max centroid Y for structure promotion (m) [range: 40.0..80.0]
    double prom_assoc_pole_dist_m = 1.8;         // Association radius for promoted POLE slots (m) [range: 1.0..3.0]
    double prom_assoc_wall_dist_m = 2.5;         // Association radius for promoted WALL_BARRIER [range: 1.5..4.0]
    double prom_pos_ema_alpha = 0.50;            // Promoted slot centroid EMA alpha [range: 0.2..0.8]
    double prom_size_ema_alpha = 0.35;           // Promoted slot size EMA alpha [range: 0.1..0.6]
    int32_t prom_confirm_hits = 4;               // Hits required before emitting P20001+ [range: 2..8]
    int32_t prom_max_miss_confirmed = 3;         // Max misses for confirmed promoted slot [range: 1..6]
    int32_t prom_max_miss_tentative = 1;         // Max misses for tentative promoted slot [range: 1..3]
    double prom_survive_min_y_m = 0.5;           // Min Y for promoted slot retention (m) [range: 0.0..2.0]
    double prom_survive_max_y_m = 75.0;          // Max Y for promoted slot retention (m) [range: 40.0..80.0]
    double prom_survive_max_abs_x_m = 8.0;       // Max |x| for promoted slot retention (m) [range: 5.0..12.0]
};

// ---------------------------------------------------------------------------
// Engine Top-Level Cross-Path Dynamic-First Arbitration (src/engine.cpp)
// ---------------------------------------------------------------------------
struct EngineArbitrationTuning {
    int32_t min_dyn_hits = 3;                    // Min hits for D* to carve DOGMa & suppress S* [range: 2..8]
    double min_wspd_vru_mps = 0.65;              // Min world speed for compact VRU carve-out (m/s) [range: 0.4..1.2]
    float vru_max_major_m = 1.8f;                // Max major extent to apply VRU speed threshold [range: 1.2..2.5]
    double min_wspd_vehicle_mps = 1.50;          // Min world speed for vehicle D* carve-out (m/s) [range: 1.0..2.5]
    double static_overlap_pad_m = 0.65;          // Base OBB pad suppressing S* under D* (m) [range: 0.3..1.2]
    double static_overlap_minor_cap_m = 2.0;     // Cap on S* half-minor added to overlap pad (m) [range: 1.0..3.0]
    double struct_overlap_pad_m = 0.65;          // OBB pad suppressing ROAD_OBJECT/HARD_GUARD (m) [range: 0.3..1.2]
};

// ---------------------------------------------------------------------------
// Master Compile-Time Tuning Bundle
// ---------------------------------------------------------------------------
struct TrackerTuning {
    EgoMotionTuning ego{};
    PhysicsTuning physics{};
    OccupancyGridTuning grid{};
    SceneAnalyzerTuning scene{};
    PolarDbscanTuning dbscan{};
    ImmEkfTuning imm{};
    GtrackTuning gtrack{};
    TrackPromoterTuning promoter{};
    EngineArbitrationTuning arbitration{};
};

inline constexpr TrackerTuning kTuning{};

}  // namespace rpc
