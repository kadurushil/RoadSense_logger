"""
========================================================================================
RoadSense Custom Radar Perception Core — Single-Source Centralized Tuning (`tuning.py`)
========================================================================================

WHAT THIS FILE IS:
  The single authoritative home for ALL tunable algorithm parameters, thresholds, gates,
  EMA smoothing alphas, process-noise sigmas, and track lifecycle limits across every
  stage of the Custom Dual-Path Radar Tracker.

HOW IT WORKS:
  - Each pipeline stage has its own dataclass (`EgoMotionTuning`, `PhysicsTuning`, etc.).
  - `TrackerTuning` bundles all 9 stage configs + `use_json_profiles` into one object.
  - `DEFAULT_TUNING = TrackerTuning()` is used automatically when you instantiate
    `RadarPerceptionEngine()` with no arguments.
  - To experiment without editing defaults globally, instantiate `t = TrackerTuning()`,
    mutate `t.dbscan.eps_r_m = 2.5`, and pass `RadarPerceptionEngine(tuning=t)`.

JSON PROFILE INTERACTION:
  Sensor hardware calibration & 5-class scene thresholds can also load from JSON:
    - `reports/phase1_day0_baseline/radar_sensor_profile.json`
    - `reports/phase2_benchmarks/scene_structure_profile.json`
  Set `use_json_profiles = False` on `TrackerTuning` to bypass those JSON files and
  use pure in-code defaults from `profile.py`.

C++ PARITY NOTE:
  This file mirrors `app/src/main/cpp/radar_perception_core/include/tuning_params.hpp`
  (Phase 2). Keep field names, units, and default values synchronized across both.
========================================================================================
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Tuple


# ---------------------------------------------------------------------------
# Stage 0: Ego-Motion & Deterministic Doppler RANSAC
# ---------------------------------------------------------------------------
@dataclass
class EgoMotionTuning:
    # --- Deterministic 2-point Doppler RANSAC (ego/doppler_ransac.py) ---
    ransac_inlier_thresh_mps: float = 0.55       # Max |vr + vx*sin + vy*cos| to count static inlier (m/s) [range: 0.3..1.0]
    ransac_min_range_m: float = 1.5              # Ignore near-bumper points below this range in RANSAC (m) [range: 0.5..3.0]
    ransac_max_range_m: float = 80.0             # Ignore noisy extreme far returns above this range (m) [range: 40.0..120.0]
    ransac_min_points: int = 4                   # Minimum valid points required to run RANSAC [range: 3..10]
    ransac_fwd_uy_min: float = 0.35              # Min cos(az) for forward-only Hyp-0 median seed [range: 0.2..0.7]
    ransac_vy_min_mps: float = -15.0             # Reverse ego speed lower clamp (m/s) [clamp: -20.0..0.0]
    ransac_vy_max_mps: float = 45.0              # Forward ego speed upper clamp (m/s, ~162 km/h) [clamp: 20.0..60.0]
    ransac_vx_max_abs_mps: float = 4.0           # Max lateral ego slip speed clamp (m/s) [clamp: 1.0..8.0]
    ransac_pair_det_min: float = 0.16            # Min |sin(th_i - th_j)| determinant for 2-pt hypothesis [range: 0.08..0.4]
    ransac_max_seed_samples: int = 16            # Strided point cap for deterministic 2-pt pairs (O(K^2)) [range: 8..32]
    ransac_min_ls_inliers: int = 3               # Min consensus inliers before 2x2 LS refinement [range: 3..8]
    ransac_lat_reg: float = 2.0                  # Tikhonov L2 regularization on lateral vx (prevents slip drift) [range: 0.5..10.0]
    ransac_lon_reg: float = 0.02                 # Tikhonov L2 regularization on longitudinal vy [range: 0.0..0.5]
    ransac_det2_min: float = 1e-6                # Singular matrix guard for 2x2 LS inversion [clamp: > 0]

    # --- Wheel-speed reverse polarity & standstill anchor checks ---
    wheel_reverse_vy_thresh_mps: float = -0.45   # Flip unsigned wheel speed negative if RANSAC vy < this (m/s) [range: -1.0..-0.2]
    wheel_reverse_min_inlier: float = 0.45       # Min RANSAC inlier ratio to trust reverse polarity flip [range: 0.3..0.8]
    zero_vr_thresh_mps: float = 0.50             # |vr| ceiling to count a point as stationary roadside anchor (m/s) [range: 0.3..0.8]
    zero_vr_min_anchors: int = 4                 # Min zero-Doppler anchors to hold standstill lock [range: 2..8]
    imu_still_gyro_radps: float = 0.06           # Phone gyro norm below this indicates physical stillness (rad/s) [range: 0.02..0.12]

    # --- Runtime stuck-CAN watchdogs ---
    can_legit_zero_spd_mps: float = 0.25         # CAN speed below this is real stop if IMU/anchors agree (m/s) [range: 0.1..0.5]
    can_spd_stuck_eps_mps: float = 1e-4          # Consecutive CAN speed delta below this counts as frozen (m/s) [clamp: > 0]
    can_spd_stuck_diff_mps: float = 0.85         # Min |vy_r - ext_spd| discrepancy to suspect stuck CAN (m/s) [range: 0.5..2.0]
    can_spd_stuck_min_inlier: float = 0.50       # Min RANSAC inlier ratio required to flag stuck CAN [range: 0.35..0.8]
    can_spd_stuck_min_pts: int = 8               # Min radar points required to flag stuck CAN [range: 4..16]
    can_spd_stuck_streak: int = 10               # Consecutive stuck frames before falling back to RANSAC [range: 5..25]
    can_spd_recover_diff_mps: float = 0.65       # Max |vy_r - ext_spd| to clear stuck CAN flag (m/s) [range: 0.3..1.0]

    can_yaw_active_eps_radps: float = 1e-3       # |can_yaw| above this proves CAN IMU is alive (rad/s) [clamp: > 0]
    can_yaw_stuck_min_spd_mps: float = 1.0       # Ego speed above which stuck-zero CAN yaw is checked (m/s) [range: 0.5..3.0]
    can_yaw_stuck_phone_min_radps: float = 0.06  # Phone yaw above this confirms actual turn during 0 CAN yaw (rad/s) [range: 0.03..0.15]
    can_yaw_stuck_streak: int = 8                # Consecutive frames before CAN yaw watchdog switches to phone [range: 4..20]

    # --- Tiered velocity fusion & zero-lag RANSAC blending ---
    ransac_strong_min_pts: int = 8               # Min points to enable zero-lag RANSAC + CAN speed blend [range: 4..16]
    ransac_strong_min_inlier: float = 0.48       # Min inlier ratio to enable zero-lag RANSAC + CAN speed blend [range: 0.3..0.8]
    ransac_blend_max_diff_mps: float = 1.5       # Max |vy_r - ext_spd| allowed for blending (rejects truck hijack) (m/s) [range: 0.8..3.0]
    ransac_blend_wheel_weight: float = 0.55      # RANSAC weight when direct VCU wheel speed is active [range: 0.0..1.0]
    ransac_blend_tlv5_weight: float = 0.70       # RANSAC weight when only lagged TLV5 CAN speed is active [range: 0.0..1.0]
    ransac_fallback_min_inlier: float = 0.35     # Min inlier ratio in IMU+RANSAC / pure-radar fallback modes [range: 0.2..0.6]
    ransac_fallback_vx_decay: float = 0.8        # Lateral vx decay factor when RANSAC consensus is weak [range: 0.5..0.95]
    ransac_fallback_vy_decay: float = 0.9        # Longitudinal vy decay factor when RANSAC consensus is weak [range: 0.7..0.98]

    # --- EMA smoothing & straight-road deadbands ---
    alpha_v_can: float = 0.88                    # Velocity EMA alpha with CAN speed (high = fast braking response) [range: 0.5..1.0]
    alpha_v_radar: float = 0.45                  # Velocity EMA alpha in pure-radar fallback mode [range: 0.2..0.8]
    alpha_w_can: float = 0.65                    # Yaw-rate EMA alpha for chassis-bolted CAN gyro [range: 0.3..0.9]
    alpha_w_phone: float = 0.20                  # Yaw-rate EMA alpha for windshield Phone IMU (filters vibration) [range: 0.1..0.5]
    alpha_w_fallback: float = 0.40               # Yaw-rate EMA alpha when neither gyro is active [range: 0.2..0.8]
    yaw_deadband_phone_radps: float = 0.035      # Zero-clamp phone yaw jitter below this on straights (rad/s) [range: 0.01..0.06]
    yaw_deadband_can_radps: float = 0.012        # Zero-clamp CAN yaw drift below this on straights (rad/s) [range: 0.005..0.03]

    # --- Grade-safe ZUPT standstill lock & phone gyro bias learning ---
    gnss_stopped_mps: float = 0.35               # GNSS speed below this supports standstill confirmation (m/s) [range: 0.2..0.8]
    zupt_can_stop_spd_mps: float = 0.14          # CAN speed below this enters standstill hysteresis (m/s) [range: 0.05..0.3]
    zupt_can_stop_gyro_radps: float = 0.06       # Gyro norm below this enters standstill (CAN mode) (rad/s) [range: 0.02..0.12]
    zupt_can_move_spd_mps: float = 0.28          # CAN speed above this exits standstill hysteresis (m/s) [range: 0.15..0.6]
    zupt_can_move_gyro_radps: float = 0.10       # Gyro norm above this exits standstill (CAN mode) (rad/s) [range: 0.05..0.2]
    zupt_radar_stop_spd_mps: float = 0.25        # Pure-radar speed below this enters standstill (m/s) [range: 0.1..0.5]
    zupt_radar_stop_med_vr_mps: float = 0.25     # Median |vr| below this enters standstill (m/s) [range: 0.1..0.5]
    zupt_radar_stop_gyro_radps: float = 0.05     # Gyro norm below this enters standstill (radar mode) (rad/s) [range: 0.02..0.1]
    zupt_radar_move_spd_mps: float = 0.45        # Pure-radar speed above this exits standstill (m/s) [range: 0.25..0.8]
    zupt_radar_move_med_vr_mps: float = 0.45     # Median |vr| above this exits standstill (m/s) [range: 0.25..0.8]
    zupt_radar_move_gyro_radps: float = 0.09     # Gyro norm above this exits standstill (radar mode) (rad/s) [range: 0.05..0.2]
    zupt_stop_streak: int = 3                    # Consecutive stop frames before ZUPT lock engages [range: 2..6]
    zupt_move_streak: int = 2                    # Consecutive move frames before ZUPT lock releases [range: 1..4]
    phone_gyro_bias_max_radps: float = 0.04      # Only learn phone gyro zero-bias when |raw_yaw| < this (rad/s) [range: 0.02..0.08]
    phone_gyro_bias_alpha: float = 0.05          # Slow EMA rate for online gyro bias calibration [range: 0.01..0.15]


# ---------------------------------------------------------------------------
# Stage 1: Physics Preprocessor & Non-Destructive Multipath Tagger
# ---------------------------------------------------------------------------
@dataclass
class PhysicsTuning:
    # --- Adaptive motion classification (physics/physics_preprocessor.py) ---
    standstill_amb_ratio: float = 0.65           # Ambiguous jitter lower floor = ratio * static_doppler_floor [range: 0.4..0.85]
    moving_base_gate_min_mps: float = 0.90       # Minimum floor on moving static-vs-dynamic world_vr gate (m/s) [range: 0.6..1.3]
    moving_gate_base_mps: float = 0.78           # Constant term in azimuth/yaw adaptive moving gate (m/s) [range: 0.5..1.2]
    moving_gate_lat_speed_gain: float = 0.10     # Lateral speed coupling gain: + gain * ego_spd * |sin(az)| [range: 0.04..0.20]
    moving_gate_yaw_gain: float = 0.55           # Yaw-rate coupling gain: + gain * |yaw_rate| (m/s per rad/s) [range: 0.2..1.0]

    # --- Static occupancy & facade prior demotion + BPM folding guard ---
    bpm_fold_tol_mps: float = 3.5                # Distance to +-k*v_unamb (15.18 m/s) to flag BPM fold (m/s) [range: 1.5..5.0]
    static_wall_demote_wvr_mps: float = 1.40     # Breakout speed required on mature static cells (m/s) [range: 1.0..3.0]
    static_wall_standstill_hi_wvr_mps: float = 7.0  # Demote high-speed ghosts on static cells while stopped (m/s) [range: 4.0..12.0]
    facade_demote_wvr_mps: float = 1.35          # Breakout speed required on ZONE_ROAD_BOUNDARY facades (m/s) [range: 1.0..3.5]

    # --- Cluster-level static veto (parked-car Doppler FFT leakage) ---
    anchor_max_wvr_mps: float = 0.72             # Max |world_vr| to qualify as stationary anchor point (m/s) [range: 0.4..1.0]
    anchor_min_range_m: float = 1.5              # Min range for stationary anchor point (m) [range: 1.0..3.0]
    anchor_min_snr_db: float = 18.5              # Min raw SNR (dB) to act as metallic static anchor [range: 14.0..24.0]
    anchor_radius_m: float = 0.85                # Spatial neighborhood radius around anchor to check leakage (m) [range: 0.5..1.5]
    anchor_strong_snr_db: float = 21.0           # Strong single-anchor SNR that vetoes dimmer leakage tails (dB) [range: 18.0..28.0]
    anchor_strong_dsnr_db: float = 2.0           # Required (anchor_snr - tail_snr) margin for single-anchor veto (dB) [range: 1.0..6.0]
    fft_leak_max_wvr_mps: float = 2.05           # Max |world_vr| eligible for FFT leakage demotion (m/s) [range: 1.2..3.0]
    fft_leak_min_anchors: int = 2                # Min nearby static anchors to demote without strong-anchor check [range: 1..4]

    # --- Near-bumper / FOV geometry noise mask ---
    bad_geom_min_range_m: float = 1.35           # Tag points closer than this as CLUTTER_NOISE (bumper self) (m) [range: 0.8..2.0]
    bad_geom_min_y_m: float = 1.0                # Tag points behind/on bumper line as CLUTTER_NOISE (m) [range: 0.5..2.0]
    bad_geom_max_abs_az_deg: float = 62.0        # Tag points outside +-FOV as CLUTTER_NOISE (deg) [range: 55.0..75.0]

    # --- Multipath Detector 0: 3-TX BPM TX2 elevation phase-inversion ghost ---
    bpm_ghost_fold_elev_deg: float = 19.0        # |elev| cutoff when velocity is near +-15.18 m/s fold (deg) [range: 15.0..25.0]
    bpm_ghost_max_excess_snr_db: float = 3.0     # Preserve bright metallic reflectors (>=3 dB excess SNR) from false BPM tagging [range: 0.0..6.0]
    bpm_ghost_extreme_elev_deg: float = 27.0     # (Legacy/unused on non-folded points to protect broken-Z close vehicles)
    bpm_ghost_z_low_m: float = -5.5              # Underground Z cutoff (m) [range: -8.0..-3.0]
    bpm_ghost_z_high_m: float = 6.5              # Sky Z cutoff (m) [range: 4.5..10.0]

    # --- Multipath Detector 6: Behind-structure dynamic mirror suppression ---
    beyond_struct_max_snr_db: float = 2.0        # Only flag behind-wall dynamic points if dim (<2 dB) or far outside road [range: 0.0..6.0]
    beyond_struct_far_abs_x_m: float = 6.5       # Lateral distance beyond which behind-structure dynamic points are always flagged (m) [range: 4.0..10.0]

    # --- Multipath Detectors 2 & 3: Double-bounce & Trailing wake guards ---
    double_bounce_min_r_m: float = 2.5           # Min primary reflector range for 2R double-bounce check (m) [range: 1.5..5.0]
    double_bounce_max_r_m: float = 35.0          # Max primary reflector range for 2R double-bounce check (m) [range: 20.0..50.0]
    wake_min_r_m: float = 3.0                    # Min primary reflector range for trailing wake check (m) [range: 1.5..5.0]
    wake_max_dvr_mps: float = 0.55               # Max |vr_j - vr_i| for trailing wake ghost (m/s) [range: 0.3..1.0]

    # --- Multipath Detector 4: Mirror-wall ghost ---
    mirror_beyond_wall_pad_m: float = 0.6        # Min distance outside wall to suspect mirror ghost (m) [range: 0.3..1.5]
    mirror_inside_road_pad_m: float = 0.3        # Min margin inside wall for real source target (m) [range: 0.1..1.0]
    mirror_max_dx_m: float = 1.8                 # Max lateral error to reflected x_mirror (m) [range: 0.8..3.0]
    mirror_max_dy_m: float = 2.2                 # Max longitudinal error to source y (m) [range: 1.0..4.0]
    mirror_max_dvr_mps: float = 0.9              # Max Doppler difference to source target (m/s) [range: 0.4..1.5]
    mirror_min_dsnr_db: float = 3.0              # Source must exceed mirror ghost SNR by this (dB) [range: 1.0..8.0]

    # --- Multipath Detector 5: Parallel-wall vr ~ 0 double-bounce ---
    pwall_min_ego_spd_mps: float = 2.0           # Only active when ego speed >= this (m/s) [range: 1.0..4.0]
    pwall_min_y_m: float = 1.2                   # Near-wall bounce longitudinal band start (m) [range: 0.5..3.0]
    pwall_max_y_m: float = 10.5                  # Near-wall bounce longitudinal band end (m) [range: 6.0..15.0]
    pwall_min_abs_x_m: float = 1.2               # Near-wall bounce lateral band start (m) [range: 0.8..2.0]
    pwall_max_abs_x_m: float = 6.0               # Near-wall bounce lateral band end (m) [range: 3.5..9.0]
    pwall_max_abs_vr_mps: float = 1.15           # Raw Doppler near zero ceiling (constant path length) (m/s) [range: 0.6..1.8]
    pwall_min_abs_wvr_mps: float = 1.6           # World-vr floor to avoid flagging true static points (m/s) [range: 1.0..2.5]
    pwall_wall_dist_m: float = 2.2               # Proximity to smoothed guardrail line (m) [range: 1.0..3.5]
    pwall_nbr_dx_m: float = 1.6                  # Static neighbor lateral search radius (m) [range: 0.8..2.5]
    pwall_nbr_dy_m: float = 2.2                  # Static neighbor longitudinal search radius (m) [range: 1.0..3.5]
    pwall_nbr_min_count: int = 2                 # Min nearby static points to confirm adjacent wall [range: 1..4]


# ---------------------------------------------------------------------------
# Stage 2A: DOGMa Static Occupancy Grid & World-Anchored Static Tracker
# ---------------------------------------------------------------------------
@dataclass
class OccupancyGridTuning:
    # --- Grid geometry (120 x 160 = 19,200 cells @ 0.5 m) ---
    x_min_m: float = -30.0                       # Grid left lateral bound (m) [fixed to match C++ 120x160]
    x_max_m: float = 30.0                        # Grid right lateral bound (m)
    y_min_m: float = 0.0                         # Grid near longitudinal bound (m)
    y_max_m: float = 80.0                        # Grid far longitudinal bound (m)
    cell_size_m: float = 0.5                     # Square grid cell size (m)
    nx: int = 120                                # Number of X columns (60m / 0.5m)
    ny: int = 160                                # Number of Y rows (80m / 0.5m)
    ray_fracs: Tuple[float, ...] = (0.20, 0.35, 0.50, 0.65, 0.78, 0.88)  # Normalized ray-carving sample steps

    # --- Mature static prior & temporal decay ---
    mature_log_odds: float = 2.2                 # Log-odds threshold for mature static prior mask [range: 1.5..4.0]
    mature_hits: float = 2.5                     # Hit count threshold for mature static prior mask [range: 1.5..5.0]
    decay_log_odds: float = 0.965                # Per-frame (50ms) log-odds decay multiplier [range: 0.90..0.99]
    decay_hits: float = 0.97                     # Per-frame (50ms) hit-count decay multiplier [range: 0.90..0.99]

    # --- Dynamic-first carve-out & point claiming ---
    dyn_carve_pad_m: float = 0.45                # OBB padding when erasing stale static log-odds under D* (m) [range: 0.2..1.0]
    dyn_carve_hits_mult: float = 0.25            # Multiplier applied to hits inside moving D* OBB [range: 0.0..0.5]
    dyn_claim_pad_m: float = 0.55                # OBB padding when blocking D* points from entering DOGMa (m) [range: 0.2..1.0]

    # --- Ray carving & cell log-odds update ---
    ray_carve_min_range_m: float = 4.0           # Min point range to carve free space along ray (m) [range: 2.0..8.0]
    ray_carve_delta_lo: float = 0.14             # Log-odds subtracted per free-space ray sample [range: 0.05..0.30]
    hit_lo_base: float = 1.45                    # Base log-odds added per static point hit [range: 0.8..2.2]
    hit_lo_snr_gain: float = 0.14                # SNR scaling on log-odds update: base + gain * excess_snr [range: 0.05..0.25]
    hit_lo_min: float = 0.75                     # Lower clamp on single-hit log-odds increment [clamp: 0.3..1.5]
    hit_lo_max: float = 2.8                      # Upper clamp on single-hit log-odds increment [clamp: 1.5..4.0]
    log_odds_min: float = -3.0                   # Global cell log-odds lower clamp [clamp: -6.0..-1.0]
    log_odds_max: float = 8.0                    # Global cell log-odds upper clamp [clamp: 5.0..12.0]
    hits_max: float = 50.0                       # Global cell hit-count upper clamp [clamp: 20.0..100.0]
    stat_ema_alpha: float = 0.25                 # Cell running stats EMA alpha (SNR mean/var, micro-Doppler) [range: 0.1..0.5]
    z_min_weight: float = 0.05                   # Ignore Z elevation updates below this trust weight [range: 0.01..0.2]
    z_w_sum_max: float = 20.0                    # Upper clamp on accumulated Z trust weight per cell [clamp: 10.0..50.0]

    # --- Semantic cell classification masks ---
    occ_log_odds_min: float = 2.0                # Min log-odds for occupied cell classification [range: 1.2..3.5]
    occ_hits_min: float = 2.2                    # Min hits for occupied cell classification [range: 1.5..4.0]
    overhead_z_w_sum_min: float = 1.2            # Min accumulated Z weight to trust overhead gantry check [range: 0.8..3.0]
    foliage_micro_dop_ego_slope: float = 0.04    # Speed scaling on foliage micro-Doppler threshold (quantization) [range: 0.01..0.08]
    foliage_alt_snr_max_db: float = 3.5          # Upper excess SNR for dual (high-speckle + micro-Dop) foliage (dB) [range: 1.0..6.0]

    # --- Static obstacle CCL & residual guardrail extraction ---
    static_ccl_dy_rad: int = 2                   # Longitudinal CCL radius in cells (+-1.0 m) [range: 1..4]
    static_ccl_dx_rad: int = 1                   # Lateral CCL radius in cells (+-0.5 m) [range: 1..3]
    guardrail_min_span_y_m: float = 4.5          # Min longitudinal span for residual guardrail classification (m) [range: 3.0..8.0]
    guardrail_max_span_x_m: float = 2.6          # Max lateral thickness for residual guardrail classification (m) [range: 1.5..4.0]
    guardrail_min_abs_x_m: float = 2.2           # Min |x| from boresight for residual guardrail (m) [range: 1.8..3.5]
    guardrail_max_abs_x_m: float = 14.0          # Max |x| from boresight for residual guardrail (m) [range: 8.0..20.0]
    guardrail_ema_alpha: float = 0.25            # Smoothing alpha for left/right guardrail lateral lines [range: 0.1..0.5]

    # --- Two-tier safety gate for static obstacle detections ---
    two_tier_lo_inpath: float = 2.0              # Min peak log-odds for in-path static obstacle (<=2.2m) [range: 1.5..3.0]
    two_tier_lo_outer: float = 2.6               # Min peak log-odds for outer static obstacle (>2.2m) [range: 2.0..4.0]
    open_road_max_dx_m: float = 7.5              # Max lateral offset from centerline on open road (m) [range: 5.0..12.0]
    single_cell_min_snr_db: float = -1.5         # Drop outer 1-cell weak specks below this excess SNR (dB) [range: -4.0..2.0]

    # --- World-anchored static track (S10001+) association & lifecycle ---
    max_static_tracks: int = 64                  # Max concurrent static S* track slots [clamp: 16..128]
    assoc_max_dist_m: float = 2.25               # Max centroid match distance for S* association (m) [range: 1.2..3.5]
    pos_ema_alpha: float = 0.50                  # S* centroid position EMA alpha [range: 0.2..0.8]
    size_ema_alpha: float = 0.30                 # S* bounding-box extent EMA alpha [range: 0.1..0.6]
    snr_ema_alpha: float = 0.30                  # S* excess SNR EMA alpha [range: 0.1..0.6]
    confirm_hits: int = 4                        # Hits required to emit confirmed S* track [range: 2..8]
    max_miss_confirmed: int = 8                  # Max missed frames before dropping confirmed S* [range: 3..15]
    max_miss_tentative: int = 2                  # Max missed frames before dropping tentative S* [range: 1..4]
    max_miss_coast_emit: int = 4                 # Max missed frames while still emitting coasted S* [range: 1..8]
    survive_max_abs_x_m: float = 7.5             # Drop coasting S* outside this lateral limit (m) [range: 5.0..12.0]
    survive_min_y_m: float = 1.0                 # Drop coasting S* closer than this range (m) [range: 0.5..2.0]

    # --- Cross-cell motion promotion (perpendicular zero-Doppler VRU -> D*) ---
    promo_min_age: int = 5                       # Min S* age (frames) before checking lateral crawl [range: 3..10]
    promo_min_hits: int = 5                      # Min S* hits before checking lateral crawl [range: 3..10]
    promo_max_major_m: float = 3.0               # Max object major size to qualify as VRU (never cars/walls) (m) [range: 1.8..4.0]
    promo_max_match_dist_m: float = 0.85         # Tight association step gate for smooth VRU crawl (m) [range: 0.4..1.5]
    promo_max_ego_spd_mps: float = 3.5           # Only promote zero-Doppler VRUs at slow/creep ego speed (m/s) [range: 2.0..6.0]
    promo_min_y_m: float = 1.5                   # Min range for VRU promotion (m) [range: 1.0..3.0]
    promo_max_y_m: float = 22.0                  # Max range for VRU promotion (m) [range: 12.0..35.0]
    promo_max_d_center_m: float = 3.8            # Max lateral distance from curved road centerline (m) [range: 2.0..6.0]
    promo_min_disp_x_m: float = 0.85             # Min cumulative lateral displacement since birth (m) [range: 0.5..1.5]
    promo_min_vx_mps: float = 0.70               # Min estimated lateral crossing speed (m/s) [range: 0.4..1.2]
    promo_lat_dom_ratio: float = 1.15            # Require |disp_x| >= ratio * |disp_y| (blocks longitudinal lag) [range: 1.0..2.0]
    promo_min_spd_mps: float = 0.75              # Min total estimated crossing speed (m/s) [range: 0.4..1.2]
    promo_max_spd_mps: float = 4.2               # Max total estimated crossing speed (m/s) [range: 2.5..6.0]


# ---------------------------------------------------------------------------
# Stage 2A-2 & 2C: Scene Structure Classifier, Road Corridor & Free-Space
# ---------------------------------------------------------------------------
@dataclass
class SceneAnalyzerTuning:
    n_y_bins: int = 60                           # Longitudinal corridor bins (1..60 m @ 1.0 m) [fixed: 60]

    # --- Curvature-predicted ego centerline (scene/road_corridor.py) ---
    curv_min_ego_spd_mps: float = 2.0            # Min ego speed to update road curvature kappa (m/s) [range: 1.0..4.0]
    curv_min_yaw_radps: float = 0.04             # Min |yaw_rate| to update road curvature kappa (rad/s) [range: 0.02..0.10]
    curv_max_abs_kappa: float = 0.015            # Max curvature clamp |1/R| (1/m, min radius ~67 m) [clamp: 0.005..0.03]
    curv_ema_alpha: float = 0.15                 # Curvature EMA smoothing alpha [range: 0.05..0.35]
    curv_decay: float = 0.78                     # Curvature decay multiplier when driving straight/stopped [range: 0.5..0.95]
    curv_zero_eps: float = 1e-4                  # Snap tiny residual kappa below this to 0.0 [clamp: > 0]
    curv_parabolic_max_y_m: float = 30.0         # Parabolic x=-0.5*k*y^2 up to this range, linear beyond (m) [range: 20.0..45.0]
    curv_denom_min_spd_mps: float = 4.5          # Speed floor in yaw_rate/v to prevent tight slow-turn spikes (m/s) [range: 2.5..8.0]

    # --- Behind-structure radial shadow sampler ---
    behind_free_radii_m: Tuple[float, ...] = (1.5, 2.0, 2.5, 3.0, 3.5)  # Radial offsets behind candidate corner (m)
    behind_free_lo_thresh: float = -0.15         # Log-odds below this counts as free space behind object [range: -0.5..0.0]

    # --- Structure Classifier (scene/structure_classifier.py) ---
    step2a_ccl_dy_rad: int = 2                   # Step 2A isotropic CCL longitudinal radius (cells) [range: 1..4]
    step2a_ccl_dx_rad: int = 2                   # Step 2A isotropic CCL lateral radius (cells) [range: 1..4]
    step2a_min_cells: int = 4                    # Min cells for Step 2A building/wall candidate [range: 3..8]
    wake_guard_max_hits: float = 3.0             # Max mean hits for transverse crossing-pedestrian wake veto [range: 1.5..5.0]

    col_band_max_abs_x_m: float = 16.0           # Max |x| for longitudinal column-band wall detection (m) [range: 10.0..25.0]
    col_band_min_hits: int = 4                   # Min occupied cells in 3-col window for column-band wall [range: 3..8]

    corner_min_cells: int = 2                    # Min cells for building-corner absorption candidate [range: 2..5]

    pole_compact_y_rad: int = 3                  # Longitudinal window (+-1.5m) for pole compactness count [range: 2..5]
    pole_compact_x_rad: int = 2                  # Lateral window (+-1.0m) for pole compactness count [range: 1..3]
    pole_compact_max_cnt: int = 2                # Max bright cells in window to qualify as isolated pole [range: 1..4]
    pole_wide_body_min_cells: int = 3           # Adjacent non-wall cells >= this vetoes pole (parked car corner) [range: 2..6]
    pole_wall_nbr_y_rad: int = 5                 # Longitudinal window (+-2.5m) to measure wall contrast around pole [range: 3..8]
    pole_wall_nbr_x_rad: int = 1                 # Lateral window (+-0.5m) to measure wall contrast around pole [range: 1..3]
    pole_body_y_rad: int = 3                     # Longitudinal window (+-1.5m) for attached car body check [range: 2..5]

    foliage_fallback_min_cells: int = 6          # Min cells to emit FOLIAGE_CURB even if span_y < min_span [range: 4..12]

    sid_assoc_max_dist_m: float = 4.5            # Max centroid match distance for persistent W*/B*/F* IDs (m) [range: 2.0..8.0]
    bldg_emit_min_cells: int = 4                 # Min cells to emit BUILDING box [range: 3..8]
    wall_ccl_dy_rad: int = 4                     # Wall CCL longitudinal bridge (+-2.0m merges one wall) [range: 2..6]
    wall_ccl_dx_rad: int = 2                     # Wall CCL lateral bridge (+-1.0m) [range: 1..4]
    wall_emit_min_cells: int = 3                 # Min cells to emit WALL box [range: 2..6]
    wall_nms_max_dx_cells: float = 3.0           # Lateral proximity (cells) for parallel-wall NMS merge [range: 1.5..6.0]
    wall_nms_dy_pad_cells: int = 5               # Longitudinal overlap pad (cells) for parallel-wall NMS merge [range: 2..10]
    pole_ccl_rad: int = 1                        # CCL radius (cells) to merge adjacent cells of one pole [range: 1..2]
    road_obj_min_cells: int = 4                  # Min cells to emit HARD_GUARD / ROAD_OBJECT box [range: 2..8]
    obb_overlap_pad_m: float = 0.25              # Pad (m) for structure OBB overlap deduplication [range: 0.0..0.6]
    obb_major_probe_frac: float = 0.35           # Fractional major-axis endpoint probe for containment check [range: 0.2..0.5]

    # --- Dynamic road corridor ray-cast & smoothing (scene/road_corridor.py) ---
    raycast_barrier_lo: float = 2.8              # Log-odds for generic mature barrier in ray-cast [range: 2.0..4.0]
    raycast_barrier_hits: float = 3.0            # Hits for generic mature barrier in ray-cast [range: 2.0..5.0]
    raycast_max_abs_x_m: float = 18.0            # Max outward ray-cast distance from centerline (m) [range: 10.0..25.0]
    raycast_pull_in_alpha: float = 0.55          # Fast EMA alpha when wall moves closer to ego [range: 0.3..0.8]
    raycast_widen_alpha: float = 0.25            # Gentler EMA alpha when corridor widens [range: 0.1..0.5]
    raycast_miss_open_frames: int = 3            # Missed frames before side wall clears at intersection [range: 2..6]
    zone_band_outer_m: float = 1.2               # ZONE_ROAD_BOUNDARY thickness outside wall line (m) [range: 0.5..2.5]
    zone_band_inner_m: float = 1.0               # ZONE_ROAD_BOUNDARY thickness inside wall line (m) [range: 0.5..2.0]
    corridor_width_max_y_bin: int = 45           # Max longitudinal bin (m) used to estimate median corridor width [range: 25..60]
    corridor_width_init_m: float = 5.0           # Initial left/right corridor half-width EMA seed (m) [range: 3.0..8.0]

    # --- Stage 2C: Smart obstacle-carved drivable free-space envelope ---
    freespace_ego_half_w_m: float = 0.85         # Half-width of center ego driving tube (1.70 m total) (m) [range: 0.65..1.2]
    freespace_min_pass_w_m: float = 1.70         # Minimum passable gap before SQUEEZE truncation (m) [range: 1.4..2.5]
    freespace_max_horizon_m: float = 55.0        # Maximum drivable free-space lookahead horizon (m) [clamp: 30.0..60.0]
    freespace_default_half_w_m: float = 4.5      # Fallback half-width when no side walls detected (m) [range: 3.0..7.0]
    freespace_edge_max_abs_m: float = 9.5        # Max corridor half-width clamp relative to centerline (m) [clamp: 5.0..15.0]
    freespace_speed_horizon_base_m: float = 22.0 # Base lookahead at 0 m/s (m) [range: 15.0..30.0]
    freespace_speed_horizon_gain: float = 2.6    # Extra lookahead per m/s of ego speed (s) [range: 1.5..4.0]
    freespace_min_horizon_m: float = 18.0        # Minimum open-road horizon clamp (m) [clamp: 10.0..25.0]
    freespace_vis_percentile: float = 92.0       # Forward point range percentile for radar visibility reach [range: 80.0..98.0]
    freespace_vis_pad_m: float = 4.0             # Extra margin added to radar visibility percentile (m) [range: 0.0..8.0]
    freespace_solid_occ_lo: float = 2.6          # Min log-odds for grid-level frontal blocker scan [range: 2.0..4.0]
    freespace_solid_occ_hits: float = 2.5        # Min hits for grid-level frontal blocker scan [range: 1.5..4.0]
    freespace_side_wall_scan_m: float = 2.2      # Lateral band for narrow-first side-wall edge carving (m) [range: 1.5..3.5]
    freespace_track_lon_pad_near_m: float = 0.7  # Longitudinal near-bumper safety pad for track truncation (m) [range: 0.3..1.5]
    freespace_track_lon_pad_far_m: float = 0.5   # Longitudinal far-bumper pad for shoulder carving (m) [range: 0.2..1.2]
    freespace_track_lat_pad_m: float = 0.35      # Lateral clearance pad around track footprints (m) [range: 0.15..0.8]
    freespace_taper_in_m: float = 2.0            # Longitudinal ramp-in distance for shoulder carving (m) [range: 1.0..4.0]
    freespace_taper_out_m: float = 1.5           # Longitudinal ramp-out distance for shoulder carving (m) [range: 0.5..3.0]
    freespace_squeeze_back_m: float = 0.8        # Back-off distance before pinch-point squeeze (m) [range: 0.3..1.5]
    freespace_init_len_m: float = 30.0           # Initial smoothed drivable length on reset (m) [range: 15.0..50.0]
    freespace_shrink_alpha: float = 0.65         # Fast EMA alpha when obstacle appears ahead [range: 0.4..0.9]
    freespace_expand_alpha: float = 0.18         # Smooth EMA alpha when forward path clears [range: 0.05..0.4]


# ---------------------------------------------------------------------------
# Stage 2B-2: Strictly 2D Sensor-Native Polar + Doppler DBSCAN
# ---------------------------------------------------------------------------
@dataclass
class PolarDbscanTuning:
    eps_r_m: float = 2.0                         # Range neighborhood radius (m) [range: 1.0..3.5]
    min_az_deg: float = 4.5                      # Minimum angular neighborhood floor (deg) [range: 2.5..8.0]
    veh_width_m: float = 2.3                     # Physical width for adaptive eps_theta(R) = atan2(W, R) (m) [range: 1.5..3.5]
    eps_vr_mps: float = 1.35                     # World radial Doppler neighborhood radius (m/s) [range: 0.8..2.5]
    min_pts: int = 2                             # Min cluster size (Phase 1: median >15m cars = 2 pts) [clamp: 2..5]
    allow_single_pt_far_birth: bool = True       # Enable 1-pt birth for isolated fast far-field targets [bool]
    single_pt_min_range_m: float = 18.0          # Minimum range for 1-pt far birth (m) [range: 12.0..30.0]
    single_pt_min_excess_snr_db: float = 0.0     # Minimum excess SNR for 1-pt far birth (dB) [range: -2.0..5.0]
    single_pt_min_abs_wvr_mps: float = 1.6       # Minimum |world_vr| for 1-pt far birth (m/s) [range: 1.0..3.0]
    single_pt_max_abs_x_m: float = 8.5           # Maximum lateral offset for 1-pt far birth (m) [range: 4.0..12.0]


# ---------------------------------------------------------------------------
# Stage 2B-1: 6D 2-Model CV/CA IMM-EKF Linear Algebra
# ---------------------------------------------------------------------------
@dataclass
class ImmEkfTuning:
    # --- Markov transition matrix [[CV->CV, CV->CA], [CA->CV, CA->CA]] ---
    pi_cv_to_cv: float = 0.94                    # Probability of staying in CV model [clamp: 0.5..0.99]
    pi_ca_to_ca: float = 0.90                    # Probability of staying in CA model [clamp: 0.5..0.99]

    # --- Model 0: Constant Velocity (CV) ---
    cv_accel_decay: float = 0.4                  # Acceleration damping per step in CV mode [clamp: 0.0..0.8]
    cv_sa_lat: float = 0.55                      # Lateral accel process noise sigma (m/s^2) [range: 0.2..1.5]
    cv_sa_lon: float = 1.20                      # Longitudinal accel process noise sigma (m/s^2) [range: 0.5..3.0]
    cv_g_accel: float = 0.2                      # Acceleration coupling weight in CV G vector [range: 0.0..0.5]

    # --- Model 1: Constant Acceleration (CA) ---
    ca_accel_decay: float = 0.92                 # Acceleration persistence per step in CA mode [clamp: 0.7..1.0]
    ca_sj_lat: float = 0.65                      # Lateral jerk process noise sigma (m/s^3) [range: 0.2..2.0]
    ca_sj_lon: float = 1.80                      # Longitudinal jerk process noise sigma (m/s^3) [range: 0.8..4.0]

    # --- Initialization & model probability clamping ---
    init_p0_diag: Tuple[float, ...] = (0.7, 0.7, 2.5, 2.0, 1.0, 1.8)  # Initial 6D covariance diag [px,py,vx,vy,ax,ay]
    init_mu_spawn: Tuple[float, float] = (0.65, 0.35)   # Initial [CV, CA] mode probabilities at track birth
    init_mu_default: Tuple[float, float] = (0.6, 0.4)   # Slot default [CV, CA] mode probabilities
    mu_min: float = 0.02                         # Lower clamp preventing mode extinction [clamp: 0.005..0.1]
    mu_max: float = 0.98                         # Upper clamp preventing mode lock-in [clamp: 0.90..0.995]

    # --- Single-hit lateral velocity spike clamp ---
    early_hits_thresh: int = 5                   # Hits <= this (or 1-pt update) use tighter dvx clamp [range: 3..8]
    max_dvx_early_or_1pt: float = 1.35           # Max single-step |dvx| on young/1-pt tracks (m/s) [range: 0.8..2.5]
    max_dvx_mature: float = 2.6                  # Max single-step |dvx| on mature multi-pt tracks (m/s) [range: 1.5..4.5]
    clamped_ax_lim: float = 2.5                  # Clamp lateral accel ax when dvx spike is capped (m/s^2) [clamp: 1.0..5.0]


# ---------------------------------------------------------------------------
# Stage 2B: GTRACK Manager, Lifecycle & DOGMa Static Arbitration
# ---------------------------------------------------------------------------
@dataclass
class GtrackTuning:
    max_dynamic_tracks: int = 64                 # Fixed pre-allocated dynamic track pool size [clamp: 16..128]

    # --- Polar Mahalanobis point-to-track allocation ---
    alloc_min_range_m: float = 0.5               # Skip allocation for tracks below this range (m) [range: 0.2..1.5]
    alloc_max_range_m: float = 110.0             # Skip allocation for tracks beyond this range (m) [range: 80.0..150.0]
    alloc_vr_var_pad: float = 0.35               # Extra Doppler variance in allocation gate (m/s)^2 [range: 0.1..0.8]
    chi2_lim_confirmed: float = 16.0             # 3-DOF chi-squared gate for confirmed/coasted tracks [range: 10.0..25.0]
    chi2_lim_tentative: float = 10.5             # 3-DOF chi-squared gate for tentative tracks [range: 6.0..16.0]
    max_dr_confirmed_m: float = 3.8              # Hard range gate for confirmed tracks (m) [range: 2.0..6.0]
    max_dr_tentative_m: float = 2.6              # Hard range gate for tentative tracks (m) [range: 1.5..4.0]
    max_dth_min_deg: float = 5.0                 # Minimum hard azimuth gate floor (deg) [range: 3.0..10.0]
    max_dth_lat_confirmed_m: float = 2.2         # Lateral width for range-adaptive azimuth gate (confirmed) (m) [range: 1.2..3.5]
    max_dth_lat_tentative_m: float = 1.5         # Lateral width for range-adaptive azimuth gate (tentative) (m) [range: 0.8..2.5]
    max_dvr_confirmed_mps: float = 2.8           # Hard Doppler gate for confirmed tracks (m/s) [range: 1.5..5.0]
    max_dvr_tentative_mps: float = 2.0           # Hard Doppler gate for tentative tracks (m/s) [range: 1.0..3.5]
    tentative_priority_bias: float = 2.5         # Cost penalty so confirmed tracks win contested points [range: 0.5..6.0]

    # --- Zero-Doppler crossing VRU fallback (slow ego <= 4.0 m/s in ZONE_DRIVABLE_ROAD) ---
    zd_max_ego_spd_mps: float = 4.0              # Max ego speed for zero-Doppler VRU association fallback (m/s) [range: 2.0..6.0]
    zd_max_abs_x_m: float = 8.0                  # Max lateral offset for zero-Doppler VRU fallback (m) [range: 4.0..12.0]
    zd_min_y_m: float = 0.8                      # Min range for zero-Doppler VRU fallback (m) [range: 0.5..2.0]
    zd_max_y_m: float = 35.0                     # Max range for zero-Doppler VRU fallback (m) [range: 15.0..45.0]
    zd_assoc_radius_m: float = 1.25              # Spatial capture radius for zero-Doppler VRU points (m) [range: 0.6..2.0]

    # --- Measurement covariance & extent EMA ---
    disp_var_weight: float = 0.35                # Weight on intra-cluster spread in measurement R_eff [range: 0.1..0.8]
    snr_ema_alpha: float = 0.30                  # Track excess SNR EMA alpha [range: 0.1..0.6]
    extent_ema_alpha: float = 0.20               # Track major/minor extent EMA alpha [range: 0.1..0.5]
    extent_ori_min_spd_mps: float = 0.8          # Min world speed to align box orientation to heading (m/s) [range: 0.4..1.5]

    # --- Range-rate (dR/dt) vs. Doppler consistency & Angle-FFT sidelobe rejection ---
    dop_cons_max_gap_steps: int = 3              # Max missed steps between hits to integrate dR vs vr*dt [range: 1..5]
    dop_cons_min_dur_s: float = 0.09             # Min integrated time before evaluating rate_err (s) [range: 0.05..0.25]
    dop_cons_min_hits: int = 3                   # Min hits before evaluating rate_err [range: 2..5]
    dop_kill_min_dur_s: float = 0.45             # Min duration for universal dR/dt vs Doppler mismatch kill (s) [range: 0.25..0.8]
    dop_kill_min_hits: int = 6                   # Min hits for universal dR/dt mismatch kill [range: 4..10]
    dop_kill_min_abs_vdop_mps: float = 1.5       # Only apply universal mismatch kill when |v_dop| > this (m/s) [range: 0.8..3.0]
    dop_kill_abs_err_mps: float = 2.8            # Absolute |v_geom - v_dop| kill threshold (m/s) [range: 1.8..4.5]
    dop_kill_rel_err: float = 0.55               # Relative error fraction |v_geom - v_dop| / |v_dop| [range: 0.35..0.8]
    sidelobe_min_abs_az_deg: float = 20.0        # Min |az| to check 8-ant angle-FFT wall sidelobe (deg) [range: 15.0..30.0]
    sidelobe_min_ego_spd_mps: float = 2.5        # Min ego speed for wall sidelobe ghost check (m/s) [range: 1.5..4.0]
    sidelobe_max_vdop_mps: float = -0.5          # Sidelobe ghosts appear approaching (v_dop < this) (m/s) [range: -1.5..0.0]
    sidelobe_d_sins: Tuple[float, ...] = (0.375, 0.625, 0.28)  # 8-antenna FFT sidelobe sin(theta) shifts
    sidelobe_vr_tol_min_mps: float = 1.1         # Min Doppler match tolerance to aliased wall ray (m/s) [range: 0.6..2.0]
    sidelobe_vr_tol_rel: float = 0.35            # Relative Doppler match tolerance to aliased wall ray [range: 0.2..0.5]
    sidelobe_rate_err_mps: float = 1.10          # Rate error floor to suspect angle-FFT sidelobe (m/s) [range: 0.6..2.0]
    sidelobe_geom_ratio: float = 0.55            # Suspect sidelobe if |v_geom| <= ratio * |v_dop| [range: 0.3..0.8]
    sidelobe_kill_min_hits: int = 5              # Min hits before killing suspected angle-FFT sidelobe [range: 3..8]
    sidelobe_kill_min_dur_s: float = 0.25        # Min duration before killing suspected angle-FFT sidelobe (s) [range: 0.15..0.5]

    # --- Bayesian existence & confirmation lifecycle ---
    exist_hit_base: float = 0.85                 # Base log-odds existence boost per hit [range: 0.4..1.5]
    exist_nis_thresh: float = 9.0                # 3-DOF NIS cutoff for good vs poor innovation bonus [range: 6.0..12.0]
    exist_nis_good_bonus: float = 0.55           # Log-odds bonus when NIS < exist_nis_thresh [range: 0.2..1.0]
    exist_nis_poor_bonus: float = 0.25           # Log-odds bonus when NIS >= exist_nis_thresh [range: 0.0..0.5]
    exist_snr_gain: float = 0.12                 # Log-odds scaling per dB of excess SNR [range: 0.05..0.25]
    exist_snr_min: float = -0.35                 # Lower clamp on SNR existence bonus [clamp: -0.8..0.0]
    exist_snr_max: float = 0.55                  # Upper clamp on SNR existence bonus [clamp: 0.2..1.0]
    exist_lo_max: float = 6.0                    # Log-odds existence upper clamp (P ~ 0.9975) [clamp: 4.0..10.0]
    exist_lo_min: float = -5.0                   # Log-odds existence lower clamp (P ~ 0.0067) [clamp: -8.0..-2.0]
    exist_miss_decay_confirmed: float = 0.36     # Log-odds decay per missed frame (confirmed/coasted) [range: 0.15..0.7]
    exist_miss_decay_tentative: float = 0.95     # Log-odds decay per missed frame (tentative) [range: 0.5..1.5]

    conf_disp_rate_ratio: float = 0.24           # Min (world_disp/elapsed) / min(world_spd,16) to confirm [range: 0.12..0.45]
    conf_disp_override_m: float = 1.8            # Unconditional displacement override for confirmation (m) [range: 1.0..3.0]
    conf_min_hits_boundary: int = 4              # Required hits to confirm on ZONE_ROAD_BOUNDARY [range: 3..10]
    conf_min_hits_suspect: int = 6               # Required hits when sidelobe suspected or rate_err high [range: 4..10]
    conf_min_hits_normal: int = 3                # Standard hits required to confirm open-road track [range: 2..6]
    conf_fast_hits: int = 2                      # Fast-track confirmation hits on clean open road [range: 2..5]
    conf_fast_disp_m: float = 1.0                # Min world displacement for fast-track confirmation (m) [range: 0.6..2.0]
    conf_fast_dense_hits: int = 2                # Fast-track hits when cluster has > conf_fast_dense_min_pts points [range: 2..4]
    conf_fast_dense_min_pts: int = 4             # Strict '>' point-count threshold (>4 means >=5 pts) for 2-hit fast confirm [range: 3..8]
    conf_fast_dense_disp_m: float = 0.20         # Min world displacement for 2-hit dense (>4 pts) fast confirm (m) [range: 0.1..0.6]
    conf_disp_req_boundary_m: float = 0.80       # Min world displacement to confirm on road boundary (m) [range: 0.4..2.0]
    conf_disp_req_normal_m: float = 0.45         # Min world displacement to confirm on open road (m) [range: 0.2..1.0]
    conf_rate_err_strict_mps: float = 1.35       # Rate error above this forces suspect hit count (m/s) [range: 0.8..2.2]
    conf_lat_vx_normal_mps: float = 2.2          # Max |vx_w| for immediate lateral confirmation (m/s) [range: 1.2..3.5]
    conf_lat_vx_high_mps: float = 6.5            # Max |vx_w| allowed even after extra hits/duration (m/s) [range: 4.0..10.0]
    conf_lat_vx_high_hits: int = 5               # Required hits for high-|vx| crossing vehicle confirmation [range: 3..8]
    conf_lat_vx_high_dur_s: float = 0.25         # Required Doppler consistency duration for high-|vx| (s) [range: 0.15..0.5]
    conf_min_p_exist: float = 0.74               # Min Bayesian existence probability to confirm [clamp: 0.5..0.9]

    # --- Promoted crossing & stationary-clutter pruners ---
    promo_no_dyn_kill_streak: int = 8            # Kill promoted VRU if no MOTION_DYNAMIC hits for N frames [range: 4..15]
    promo_no_dyn_max_spd_mps: float = 0.55       # Speed ceiling for promoted no-dyn kill (m/s) [range: 0.3..1.0]
    promo_stall_age: int = 10                    # Age at which stalled promoted VRU is killed [range: 6..20]
    promo_stall_max_disp_m: float = 0.85         # Min world displacement required by promo_stall_age (m) [range: 0.4..1.5]
    stat_prune_spd_mps: float = 0.65             # World speed below this increments stationary_streak (m/s) [range: 0.3..1.0]
    stat_prune_streak_promo: int = 45            # Stationary streak to prune promoted crossing track [range: 25..70]
    stat_prune_streak_normal: int = 35           # Stationary streak to prune outer-clutter D* track [range: 20..60]
    stat_prune_outer_abs_x_m: float = 1.8        # Min |x| for outer low-SNR foliage stationary prune (m) [range: 1.2..3.0]
    stat_prune_outer_max_snr_db: float = 4.0     # Max excess SNR for outer foliage stationary prune (dB) [range: 1.0..8.0]
    handoff_stop_spd_mps: float = 0.35           # Speed below this hands stopped car from D* to S* (m/s) [range: 0.2..0.6]
    handoff_stop_streak: int = 45                # Stopped frames (~2.25s) before clean D* -> S* handoff [range: 25..80]

    # --- Coasting, termination & track merging ---
    tent_far_range_m: float = 22.0               # Range above which tentative tracks get extra miss tolerance (m) [range: 15.0..30.0]
    tent_max_miss_far: int = 3                   # Max consecutive misses for far tentative tracks [range: 2..5]
    tent_max_miss_near: int = 2                  # Max consecutive misses for near tentative tracks [range: 1..4]
    tent_min_p_exist: float = 0.18               # Kill tentative track if existence prob drops below [clamp: 0.05..0.4]
    tent_stall_age: int = 10                     # Age at which zero-displacement tentative track is killed [range: 6..20]
    tent_stall_max_disp_m: float = 0.45          # Min world displacement required by tent_stall_age (m) [range: 0.2..1.0]
    coast_vx_decay: float = 0.80                 # Lateral velocity decay per coasted miss [clamp: 0.5..0.95]
    coast_ax_decay: float = 0.50                 # Lateral accel decay per coasted miss [clamp: 0.2..0.8]
    coast_ay_decay: float = 0.70                 # Longitudinal accel decay per coasted miss [clamp: 0.3..0.9]
    coast_max_miss_lat_cross: int = 5            # Max coast misses for near lateral-crossing tracks [range: 2..10]
    coast_max_miss_normal: int = 12              # Max coast misses for mature road-aligned tracks [range: 6..20]
    coast_min_p_exist: float = 0.14              # Kill coasted track if existence prob drops below [clamp: 0.05..0.3]
    coast_emit_miss_lat_cross: int = 1           # Max misses to still emit near lateral-crossing track [range: 0..3]
    coast_emit_miss_young: int = 2               # Max misses to still emit young track (<7 hits) [range: 1..4]
    coast_emit_miss_mature: int = 8              # Max misses to still emit mature track (>=7 hits) [range: 3..12]
    coast_young_hits_thresh: int = 7             # Hits threshold separating young vs mature coast emission [range: 4..12]
    coast_lat_cross_max_y_m: float = 24.0        # Range ceiling for lateral-crossing coast guard (m) [range: 15.0..35.0]
    coast_lat_cross_min_vx_mps: float = 1.8      # |vx_w| floor for lateral-crossing coast guard (m/s) [range: 1.0..3.0]
    fov_min_y_m: float = 0.5                     # Kill coasted track closer than this range (m) [range: 0.0..1.5]
    fov_max_y_m: float = 105.0                   # Kill coasted track beyond this range (m) [range: 80.0..130.0]
    fov_max_abs_x_m: float = 55.0                # Kill coasted track outside this lateral bound (m) [range: 35.0..80.0]
    merge_max_dpos_m: float = 2.2                # Position separation below which two D* tracks merge (m) [range: 1.2..3.5]
    merge_max_dvel_mps: float = 2.2              # Velocity difference below which two D* tracks merge (m/s) [range: 1.0..4.0]

    # --- Unallocated cluster birth & static dominance arbitration ---
    birth_min_y_m: float = 1.5                   # Min cluster range for new D* track birth (m) [range: 0.8..3.0]
    birth_max_y_m: float = 95.0                  # Max cluster range for new D* track birth (m) [range: 70.0..115.0]
    birth_max_abs_x_m: float = 16.0              # Max cluster |x| for new D* track birth (m) [range: 10.0..25.0]
    birth_outer_abs_x_m: float = 9.0             # Beyond |x| > this, require >=2 pts and excess_snr >= 0 (m) [range: 6.0..14.0]
    birth_bnd_min_snr_db: float = 1.5            # Min excess SNR for 1-pt birth on ZONE_ROAD_BOUNDARY (dB) [range: 0.0..5.0]
    birth_prox_supp_m: float = 2.2               # Suppress new D* birth within this distance of active D* (m) [range: 1.2..3.5]
    promo_prox_supp_m: float = 2.0               # Suppress S*->D* promotion within this distance of active D* (m) [range: 1.0..3.0]

    arb_pole_radius_m: float = 1.25              # Exclusion radius around POLE_EXEMPT for static overlap (m) [range: 0.8..2.0]
    arb_struct_pad_m: float = 0.25               # Tight OBB pad around WALL/BUILDING/FOLIAGE_CURB (preserves roadside VRUs/cars) (m) [range: 0.1..1.0]
    arb_road_obj_pad_m: float = 0.35             # OBB pad around HARD_GUARD/ROAD_OBJECT/S* (m) [range: 0.2..1.0]
    arb_static_min_hits: int = 4                 # Min S* hits to trigger static overlap level 1 [range: 2..6]
    arb_static_min_half_maj_m: float = 1.2       # Min S* half-radius floor for static overlap (m) [range: 0.8..2.0]
    arb_birth_ov2_min_pts: int = 2               # Min cluster pts to allow D* birth on ov==2 structure [range: 2..4]
    arb_birth_ov2_min_wvr_mps: float = 1.4       # Min |world_vr| to allow moving VRU/car D* birth near ov==2 structure (m/s) [range: 1.0..4.0]
    arb_birth_ov2_min_snr_db: float = 0.0        # Min excess SNR to allow D* birth on ov==2 structure (dB) [range: -2.0..4.0]
    arb_birth_ov1_min_pts: int = 2               # Min cluster pts to allow D* birth on ov==1 static object [range: 2..4]
    arb_birth_ov1_min_wvr_mps: float = 1.2       # Min |world_vr| to allow D* birth on ov==1 static object (m/s) [range: 0.8..3.5]
    arb_prune_ov2_min_spd_mps: float = 1.0       # Prune stalled/jitter D* on ov==2 below this world speed (m/s) [range: 0.7..3.0]
    arb_prune_ov2_early_hits: int = 5            # Young-track hit ceiling for stricter ov==2 speed prune [range: 3..10]
    arb_prune_ov2_early_spd_mps: float = 1.6     # Prune young D* on ov==2 below this speed (m/s) [range: 1.0..5.0]
    arb_prune_ov2_stall_age: int = 6             # Age to check stalled displacement on ov==2 [range: 4..10]
    arb_prune_ov2_stall_disp_m: float = 0.9      # Min world displacement on ov==2 by stall age (m) [range: 0.5..2.0]
    arb_prune_ov1_promo_spd_mps: float = 0.50    # Prune stalled promoted VRU on ov==1 below this speed (m/s) [range: 0.2..1.0]
    arb_prune_ov1_promo_hits: int = 6            # Min hits before pruning stalled promoted VRU on ov==1 [range: 4..10]
    arb_prune_ov1_min_spd_mps: float = 0.90      # Prune any D* on ov==1 below this world speed (m/s) [range: 0.6..2.5]
    arb_prune_ov1_early_hits: int = 4            # Young-track hit ceiling for stricter ov==1 speed prune [range: 2..8]
    arb_prune_ov1_early_spd_mps: float = 1.3     # Prune young D* on ov==1 below this speed (m/s) [range: 0.9..3.5]
    arb_prune_ov1_stall_age: int = 6             # Age to check stalled displacement on ov==1 [range: 4..10]
    arb_prune_ov1_stall_disp_m: float = 0.80     # Min world displacement on ov==1 by stall age (m) [range: 0.4..2.0]

    # --- Track classification hint ---
    vehicle_min_major_m: float = 2.2             # Major extent >= this classifies D* as VEHICLE vs VRU (m) [range: 1.6..3.0]
    vehicle_min_excess_snr_db: float = 1.5       # Or excess SNR >= this classifies D* as VEHICLE vs VRU (dB) [range: 0.0..4.0]


# ---------------------------------------------------------------------------
# Stage 2D: Semantic Track Promotion & ADAS Relevance Gate
# ---------------------------------------------------------------------------
@dataclass
class TrackPromoterTuning:
    z_trust_min: float = 0.35                    # Min point z_trust_weight to include in median Z estimate [range: 0.1..0.6]
    dyn_obb_veto_pad_m: float = 0.45             # OBB pad around D* to veto overlapping S* static tracks (m) [range: 0.2..1.0]
    hard_guard_match_pad_m: float = 0.45         # OBB pad to keep S* inside HARD_GUARD exempt from wall veto (m) [range: 0.2..1.0]
    veto_struct_pad_m: float = 0.50              # OBB pad around FOLIAGE_CURB / outer WALL to suppress S* (m) [range: 0.2..1.0]
    guard_consolidate_pad_m: float = 0.60        # OBB pad to merge multiple S* fragments into 1 HARD_GUARD (m) [range: 0.3..1.2]
    prom_owner_pad_m: float = 0.55               # OBB pad to skip promotion if already owned by D* or S* (m) [range: 0.2..1.0]
    prom_emit_overlap_pad_m: float = 0.45        # OBB pad to block overlapping promoted P20001+ emission (m) [range: 0.2..1.0]

    pole_match_dist_m: float = 1.25              # Max distance from S* to POLE_EXEMPT for POLE label (m) [range: 0.8..2.0]
    pole_max_size_m: float = 1.8                 # Max S* box extent to qualify as POLE (m) [range: 1.2..2.5]
    pole_min_snr_db: float = 4.5                 # Min S* excess SNR to qualify as metallic POLE (dB) [range: 2.0..8.0]
    parked_min_maj_m: float = 2.8                # Min major extent for PARKED_VEHICLE classification (m) [range: 2.2..3.5]
    parked_max_maj_m: float = 9.5                # Max major extent for PARKED_VEHICLE (filters long walls) (m) [range: 6.0..14.0]
    parked_min_min_m: float = 1.2                # Min minor extent for PARKED_VEHICLE (filters thin curbs) (m) [range: 0.8..1.8]
    parked_min_area_m2: float = 3.5              # Min box area for PARKED_VEHICLE (m^2) [range: 2.0..6.0]
    parked_min_snr_db: float = 3.0               # Min S* excess SNR for metallic PARKED_VEHICLE (dB) [range: 1.0..6.0]
    hard_guard_cls_dist_m: float = 1.6           # Distance to HARD_GUARD for elevated STATIC_HAZARD conf (m) [range: 1.0..2.5]

    prom_min_cy_m: float = 1.0                   # Min centroid Y for structure promotion (m) [range: 0.5..3.0]
    prom_max_cy_m: float = 75.0                  # Max centroid Y for structure promotion (m) [range: 40.0..80.0]
    prom_assoc_pole_dist_m: float = 1.8          # Association radius for promoted POLE slots (m) [range: 1.0..3.0]
    prom_assoc_wall_dist_m: float = 2.5          # Association radius for promoted WALL_BARRIER slots (m) [range: 1.5..4.0]
    prom_pos_ema_alpha: float = 0.50             # Promoted slot centroid EMA alpha [range: 0.2..0.8]
    prom_size_ema_alpha: float = 0.35            # Promoted slot size EMA alpha [range: 0.1..0.6]
    prom_confirm_hits: int = 4                   # Consecutive hits required before emitting P20001+ [range: 2..8]
    prom_max_miss_confirmed: int = 3             # Max missed frames for confirmed promoted slot [range: 1..6]
    prom_max_miss_tentative: int = 1             # Max missed frames for tentative promoted slot [range: 1..3]
    prom_survive_min_y_m: float = 0.5            # Min Y for promoted slot retention (m) [range: 0.0..2.0]
    prom_survive_max_y_m: float = 75.0           # Max Y for promoted slot retention (m) [range: 40.0..80.0]
    prom_survive_max_abs_x_m: float = 8.0        # Max |x| for promoted slot retention (m) [range: 5.0..12.0]


# ---------------------------------------------------------------------------
# Engine Top-Level Cross-Path Dynamic-First Arbitration (engine.py)
# ---------------------------------------------------------------------------
@dataclass
class EngineArbitrationTuning:
    min_dyn_hits: int = 3                        # Min hits for D* to carve DOGMa & suppress S*/ROAD_OBJECT [range: 2..8]
    min_wspd_vru_mps: float = 0.65               # Min world speed for compact VRU to carve DOGMa (m/s) [range: 0.4..1.2]
    vru_max_major_m: float = 1.8                 # Max major extent to apply VRU speed threshold vs vehicle (m) [range: 1.2..2.5]
    min_wspd_vehicle_mps: float = 1.50           # Min world speed for vehicle D* to carve DOGMa (m/s) [range: 1.0..2.5]
    static_overlap_pad_m: float = 0.65           # Base OBB pad when suppressing S* under moving D* (m) [range: 0.3..1.2]
    static_overlap_minor_cap_m: float = 2.0      # Cap on S* half-minor extent added to overlap pad (m) [range: 1.0..3.0]
    struct_overlap_pad_m: float = 0.65           # OBB pad when suppressing ROAD_OBJECT/HARD_GUARD under D* (m) [range: 0.3..1.2]


# ---------------------------------------------------------------------------
# Master Tuning Bundle
# ---------------------------------------------------------------------------
@dataclass
class TrackerTuning:
    """Complete single-file tuning bundle for RadarPerceptionEngine."""

    use_json_profiles: bool = True               # True = load reports/*_profile.json if on disk; False = code defaults
    ego: EgoMotionTuning = field(default_factory=EgoMotionTuning)                 # Stage 0 tuning
    physics: PhysicsTuning = field(default_factory=PhysicsTuning)                 # Stage 1 tuning
    grid: OccupancyGridTuning = field(default_factory=OccupancyGridTuning)        # Stage 2A grid/static tuning
    scene: SceneAnalyzerTuning = field(default_factory=SceneAnalyzerTuning)       # Stage 2A-2/2C scene/corridor tuning
    dbscan: PolarDbscanTuning = field(default_factory=PolarDbscanTuning)          # Stage 2B-2 Polar DBSCAN tuning
    imm: ImmEkfTuning = field(default_factory=ImmEkfTuning)                       # Stage 2B-1 6D IMM-EKF tuning
    gtrack: GtrackTuning = field(default_factory=GtrackTuning)                    # Stage 2B GTRACK/arbitration tuning
    promoter: TrackPromoterTuning = field(default_factory=TrackPromoterTuning)    # Stage 2D Track Promoter tuning
    arbitration: EngineArbitrationTuning = field(default_factory=EngineArbitrationTuning)  # Top-level OBB arbitration
    stage_b_mode: str = "ACTIVE"                 # Stage B Vision-supervised classifier: "OFF" | "SHADOW" | "ACTIVE"
    stage_b_model_path: str = ""                 # Optional override path to radar_track_classifier.json ("" = default assets/)


DEFAULT_TUNING = TrackerTuning()                 # Shared immutable-convention default singleton used by engine
