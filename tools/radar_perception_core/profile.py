"""
========================================================================================
Sensor Calibration & Empirical Scene-Structure Profiles (`profile.py`)
========================================================================================

WHAT THIS FILE DOES:
  Defines and loads hardware-grounded physics & scene-classification profiles:
    - `RadarSensorProfile`: AWR1843BOOST chirp/antenna noise models, empirical -3.1 dB/dec
      Range-CFAR SNR reference, 25-bin two-way azimuth gain LUT, Z-trust Gaussian decay,
      multipath geometric gates, DSP Z-sign (-1.0), and BPM unambiguous velocity (15.18 m/s).
    - `SceneStructureProfile`: 6-feature physics thresholds for the 5-class DOGMa
      `StructureClassifier` (`BUILDING`, `WALL`, `FOLIAGE_CURB`, `POLE_EXEMPT`, `ROAD_OBJECT`).

HOW IT WORKS:
  - `load_default()` loads `reports/phase1_day0_baseline/radar_sensor_profile.json` and
    `reports/phase2_benchmarks/scene_structure_profile.json` if present on disk.
  - Set `TrackerTuning(use_json_profiles=False)` in `tuning.py` to bypass JSON files
    and use the in-code defaults in this file.

HOW THIS DIFFERS FROM / EXCELS OVER THE OLD ONBOARD TI TLV3 TRACKER:
  - Old tracker: assumed uniform SNR across range/azimuth and trusted raw DSP Z at all
    ranges (even though sigma_z = 0.38 + 0.115*R becomes pure noise beyond ~12 m and
    dss_data_path.c outputs inverted -sin(el) Z).
  - Custom tracker: compensates Range-CFAR & azimuth roll-off in O(1), weights Z by
    range trust, and corrects Z-axis polarity before any classification.

C++ MIRROR: `app/src/main/cpp/radar_perception_core/src/profile/sensor_profile.cpp`
========================================================================================
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

# Default empirical LUT from Phase 1 clean-DSP sweep (27 sessions, 586,539 real AWR1843 frames)
DEFAULT_AZ_GRID_DEG = [float(-60 + 5 * i) for i in range(25)]
DEFAULT_GAIN_LUT_DB = [
    -4.564, -10.648, -10.902, -10.276, -9.099, -9.336, -10.251, -10.349,
    -9.011,  -6.697,  -2.439,   0.000,  0.000, -0.243,  -0.467,  -1.898,
    -3.146,  -4.955,  -7.659,  -8.258, -8.868, -9.595, -10.068, -10.484, -5.721,
]


@dataclass
class RadarSensorProfile:
    """Version-locked AWR1843BOOST physics parameters loaded from radar_sensor_profile.json."""

    # Firmware binding
    dss_version: str = "1.0.0"
    mss_version: str = "1.0.0"
    tracking_version: str = "1.0.0"

    # Polar noise model (Phase 1 empirical + DSP chirp physics)
    sigma_r_m: float = 0.22               # Range measurement std (m; chirp bin 0.68 m / sqrt(12) ~ 0.20 m)
    sigma_theta_deg_boresight: float = 1.15  # Azimuth std at boresight (deg)
    sigma_vr_mps_floor: float = 0.363     # Doppler std floor (m/s; chirp bin 0.47 m/s)
    static_doppler_floor_mps: float = 0.62   # Standstill static Doppler ceiling (absorbs +-1 FFT bin)
    moving_world_vr_static_gate_mps: float = 0.80  # Moving static-vs-dynamic residual base gate

    # Z-axis trust model (Phase 1 clean-DSP: sigma_z(R) = 0.3463 + 0.1254*R -> unreliable beyond ~12 m)
    sigma_z0_m: float = 0.3463
    sigma_z_per_meter_range: float = 0.1254
    z_reliable_max_range_m: float = 12.0
    # After z_sign = -1.0 flip, real road vehicles have P50=+1.5m and P85=+3.1m due to DSP Z scatter;
    # real overhead highway gantries/bridges sit at >= 3.85 m above the bumper mount.
    overhead_z_min_m: float = 3.85
    ground_z_max_m: float = 2.05

    # Empirical Range-CFAR SNR & Two-Way Azimuth Gain LUT
    cfar_snr_ref_db: float = 21.8         # Median boresight SNR at R=10 m (dB)
    cfar_snr_slope_db_per_dec: float = -4.35  # Empirical boresight SNR decay per decade of range
    azimuth_grid_deg: List[float] = field(default_factory=lambda: list(DEFAULT_AZ_GRID_DEG))
    two_way_gain_lut_db: List[float] = field(default_factory=lambda: list(DEFAULT_GAIN_LUT_DB))
    foliage_excess_snr_max_db: float = -2.5
    foliage_snr_var_min_db2: float = 7.0
    foliage_micro_doppler_min_mps: float = 0.25

    # Multipath geometric gates
    sidelobe_dr_m: float = 0.80
    sidelobe_dvr_mps: float = 0.40
    sidelobe_min_daz_deg: float = 8.0
    sidelobe_min_dsnr_db: float = 10.5
    double_bounce_dr_m: float = 1.50
    double_bounce_dvr_mps: float = 0.65
    double_bounce_max_daz_deg: float = 6.0
    double_bounce_min_dsnr_db: float = 5.0
    wake_behind_min_m: float = 1.0
    wake_behind_max_m: float = 6.5
    wake_max_daz_deg: float = 3.5
    wake_min_dsnr_db: float = 8.0

    # Radar mount lever arm relative to vehicle rear-axle / rotation center
    mount_x_right_m: float = 0.0
    mount_y_fwd_m: float = 1.5
    # Calibrated Phone IMU gyro sign relative to vehicle yaw (+CCW left).
    # Verified empirically on 74 real turning frames: both CAN yaw and Phone yaw are CW+,
    # so -1.0 converts CW+ sensor yaw into right-handed Radar ISO CCW+ yaw.
    phone_yaw_sign: float = -1.0
    # TI MRR120 unambiguous Doppler folding velocity (32 bins * 0.4744 m/s = 15.18 m/s)
    bpm_unambiguous_vel_mps: float = 15.18
    # TI MRR_3TX_BPM_HWA dss_data_path.c (MmwDemo_XYestimation): elevation dot product
    # TX2 * conj(overlap_az) outputs inverted -sin(el) -> real ground targets appear at negative Z.
    # -1.0 flips raw DSP Z into canonical upward-positive Z-up (+m above radar mount).
    z_sign: float = -1.0

    # Stage 2D: Semantic Static Promotion & ADAS Object Gate (Plan #136)
    enable_semantic_promotion: bool = True
    pole_promote_max_d_center_m: float = 3.5
    wall_promote_max_d_center_m: float = 2.2
    in_path_half_width_m: float = 1.8
    adjacent_lane_half_width_m: float = 4.2
    # Stage B: Vision-Supervised Probabilistic Track Classifier & Noise Gate (Plan #138)
    # 0 = OFF, 1 = SHADOW, 2 = ACTIVE
    stage_b_mode: int = 2

    @classmethod
    def from_json(cls, path: str) -> "RadarSensorProfile":
        with open(path, "r", encoding="utf-8") as f:
            d: Dict[str, Any] = json.load(f)

        fw = d.get("firmware_binding", {})
        pn = d.get("polar_noise_model", {})
        zt = d.get("z_trust_model", {})
        ar = d.get("antenna_rcs_model", {})
        mp = d.get("multipath_gates", {})

        # Floor range sigma at ~0.20 m (chirp resolution / sqrt(12)) for healthy Kalman NIS
        emp_r = float(pn.get("sigma_r_m", 0.22))
        sigma_r = max(0.20, emp_r)
        emp_az = float(pn.get("sigma_theta_deg_boresight", 1.15))
        sigma_az = max(0.90, emp_az)
        emp_vr = float(pn.get("sigma_vr_mps_floor", 0.363))
        sigma_vr = max(0.25, emp_vr)

        # Clean LUT clamp <= 0.0 dB so off-boresight never boosts gain above boresight
        raw_lut = ar.get("two_way_gain_lut_db", DEFAULT_GAIN_LUT_DB)
        clean_lut = [min(0.0, float(v)) for v in raw_lut]

        return cls(
            dss_version=str(fw.get("dss_version", "1.0.0")),
            mss_version=str(fw.get("mss_version", "1.0.0")),
            tracking_version=str(fw.get("tracking_version", "1.0.0")),
            sigma_r_m=sigma_r,
            sigma_theta_deg_boresight=sigma_az,
            sigma_vr_mps_floor=sigma_vr,
            static_doppler_floor_mps=float(np.clip(pn.get("static_doppler_99p5_mps", 0.62), 0.45, 0.72)),
            moving_world_vr_static_gate_mps=float(np.clip(pn.get("moving_world_vr_static_gate_mps", 0.80), 0.55, 1.05)),
            sigma_z0_m=float(zt.get("sigma_z0_m", 0.3463)),
            sigma_z_per_meter_range=float(zt.get("sigma_z_per_meter_range", 0.1254)),
            z_reliable_max_range_m=float(np.clip(zt.get("reliable_max_range_m", 12.0), 10.0, 20.0)),
            # Phase-1 JSON profiles had overhead_z_min_m=2.4 from before z_sign=-1.0 was applied;
            # enforce >= 3.85 m so real +1.5..+3.1m Z-up vehicles are never culled as overhead signs.
            overhead_z_min_m=max(3.85, float(zt.get("overhead_z_min_m", 3.85))),
            ground_z_max_m=float(zt.get("ground_z_max_m", 2.05)),
            z_sign=float(zt.get("z_sign", -1.0)),
            cfar_snr_slope_db_per_dec=float(ar.get("empirical_snr_vs_log10r_slope_db_per_dec", -4.35)),
            azimuth_grid_deg=[float(a) for a in ar.get("azimuth_grid_deg", DEFAULT_AZ_GRID_DEG)],
            two_way_gain_lut_db=clean_lut,
            sidelobe_dr_m=float(mp.get("sidelobe_dr_m", 0.80)),
            sidelobe_dvr_mps=float(mp.get("sidelobe_dvr_mps", 0.40)),
            sidelobe_min_daz_deg=float(mp.get("sidelobe_min_daz_deg", 8.0)),
            sidelobe_min_dsnr_db=float(mp.get("sidelobe_min_dsnr_db", 10.5)),
            double_bounce_dr_m=float(mp.get("double_bounce_dr_m", 1.50)),
            double_bounce_dvr_mps=float(mp.get("double_bounce_dvr_mps", 0.65)),
            double_bounce_max_daz_deg=float(mp.get("double_bounce_max_daz_deg", 6.0)),
            wake_behind_min_m=float(mp.get("wake_behind_min_m", 1.0)),
            wake_behind_max_m=float(mp.get("wake_behind_max_m", 6.5)),
            wake_max_daz_deg=float(mp.get("wake_max_daz_deg", 3.5)),
            wake_min_dsnr_db=float(mp.get("wake_min_dsnr_db", 8.0)),
        )

    @classmethod
    def load_default(cls) -> "RadarSensorProfile":
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        cand = os.path.join(repo_root, "reports", "phase1_day0_baseline", "radar_sensor_profile.json")
        if os.path.isfile(cand):
            return cls.from_json(cand)
        return cls()

    def lookup_two_way_gain_db(self, azimuth_deg: np.ndarray) -> np.ndarray:
        """Linearly interpolates empirical two-way azimuth gain roll-off (<= 0 dB)."""
        az = np.asarray(azimuth_deg, dtype=np.float64)
        return np.interp(az, self.azimuth_grid_deg, self.two_way_gain_lut_db)

    def compute_excess_snr_db(
        self,
        snr_db: np.ndarray,
        range_m: np.ndarray,
        azimuth_deg: np.ndarray,
    ) -> np.ndarray:
        """
        Computes empirical range-CFAR and azimuth-gain compensated Excess SNR (dB).
        Flat across 5..80 m because TI AWR1843 peakVal is Range-CFAR SNR (-3.1 dB/dec).
        """
        r_safe = np.maximum(np.asarray(range_m, dtype=np.float64), 1.0)
        gain_db = self.lookup_two_way_gain_db(azimuth_deg)
        expected_bg = self.cfar_snr_ref_db + self.cfar_snr_slope_db_per_dec * np.log10(r_safe / 10.0) + gain_db
        return np.asarray(snr_db, dtype=np.float64) - expected_bg

    def compute_z_trust_weight(self, range_m: np.ndarray) -> np.ndarray:
        """Inverse-variance Gaussian decay weight for AWR1843 Z elevation (0 beyond ~15 m)."""
        r = np.asarray(range_m, dtype=np.float64)
        rmax = max(self.z_reliable_max_range_m, 5.0)
        w = np.exp(-((r / rmax) ** 2))
        return np.where(r <= rmax * 1.4, w, 0.0)

    def polar_measurement_variances(
        self,
        range_m: float,
        azimuth_rad: float,
        excess_snr_db: float,
    ) -> Tuple[float, float, float]:
        """Returns empirical polar measurement noise variances (var_r, var_theta_rad2, var_vr)."""
        cos_th = max(abs(math.cos(azimuth_rad)), 0.35)
        snr_scale = 1.0 if excess_snr_db >= -2.0 else min(2.5, 1.0 + 0.15 * (-2.0 - excess_snr_db))
        var_r = (self.sigma_r_m ** 2) * snr_scale
        sig_th_rad = math.radians(self.sigma_theta_deg_boresight) / (cos_th * cos_th)
        var_th = (sig_th_rad ** 2) * snr_scale
        var_vr = (self.sigma_vr_mps_floor ** 2) * snr_scale
        return var_r, var_th, var_vr


@dataclass
class SceneStructureProfile:
    """
    Calibrated 6-feature physics thresholds for the 5-class DOGMa SceneStructureAnalyzer
    (BUILDING, WALL, FOLIAGE_CURB, ROAD_OBJECT/HARD_GUARD, POLE_EXEMPT).
    Loaded from reports/phase2_benchmarks/scene_structure_profile.json when present.
    """

    version: str = "132c-v2"
    calibrated_from: str = "session_20261216_165154"

    # Hard inner safety gate around ego curved centerline (never suppresses road obstacles / VRUs)
    hard_inner_gate_m: float = 2.2

    # Independent Left & Right EMA-smoothed road corridor bounds
    corridor_min_half_width_m: float = 2.2
    corridor_max_half_width_m: float = 10.0
    corridor_ema_alpha: float = 0.20

    # Solid BUILDING / WALL thresholds (strict solid obstacle_cand_mask -> WALL never misclassified as foliage)
    bldg_min_d_center_m: float = 2.5
    bldg_min_l_min_m: float = 2.4
    bldg_min_area_m2: float = 8.5
    bldg_alt_l_maj_m: float = 4.5
    bldg_alt_l_min_m: float = 2.6
    # Building corner absorption (Scenario 2: S11405): short oblique stub near wall/building boundary
    corner_min_d_center_m: float = 3.8
    corner_min_hits: float = 2.4
    corner_max_behind_free_frac: float = 0.25
    corner_neighbor_radius_m: float = 3.5

    wall_min_d_center_m: float = 2.3
    wall_min_l_maj_m: float = 5.5
    wall_min_eig_ratio: float = 4.5
    wall_alt_l_maj_m: float = 7.5
    wall_alt_max_l_min_m: float = 2.5
    wall_band_min_span_y_m: float = 6.5
    # Crossing-pedestrian wake guard (Scenario 7: W9404): block transverse road-crossing streaks from WALL
    wake_guard_max_abs_x_m: float = 4.0
    wake_guard_min_angle_to_road_deg: float = 55.0

    # FOLIAGE_CURB thresholds (Scenario 1 S11285, Scenario 4 W4/W5 cam 16706..16748, Scenario 5 W9, Scenario 8 W11)
    # Un-blindfolds sparse/dense foliage cells (lo >= 1.2, hits >= 1.2, snr <= 4.5) outside hard_inner_gate_m
    foliage_min_log_odds: float = 1.2
    foliage_min_hits: float = 1.2
    foliage_max_excess_snr_db: float = 4.5
    foliage_max_solid_hits: float = 3.1      # Solid masonry walls >= 3.28 hits/cell stay WALL, never FOLIAGE_CURB
    foliage_min_d_center_m: float = 2.3
    foliage_min_cells: int = 3
    foliage_min_span_y_m: float = 2.5
    foliage_ccl_dy_rad: int = 4              # Bridge 2.0 m longitudinal gaps between sparse trees
    foliage_ccl_dx_rad: int = 3              # Bridge 1.5 m lateral branch stagger

    # Range-adaptive POLE_EXEMPT rescue (Scenario 3: S12134, S12193, S11232 + 1209 ID 7082)
    pole_near_snr_min_db: float = 6.8
    pole_near_log_odds_min: float = 5.2
    pole_mid_range_start_m: float = 12.0
    pole_mid_snr_min_db: float = 7.5
    pole_mid_log_odds_min: float = 3.8
    pole_snr_var_max_db2: float = 45.0
    pole_local_contrast_min_db: float = 2.8

    # Boundary-zone weak fragment cleanup outside hard_inner_gate_m
    suppress_weak_boundary_specks: bool = True
    weak_boundary_max_cells: int = 2
    weak_boundary_max_hits: float = 2.8

    def to_dict(self) -> Dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    def save_json(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2)

    @classmethod
    def from_json(cls, path: str) -> "SceneStructureProfile":
        with open(path, "r", encoding="utf-8") as f:
            d: Dict[str, Any] = json.load(f)
        valid = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        return cls(**valid)

    @classmethod
    def load_default(cls) -> "SceneStructureProfile":
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        cand = os.path.join(repo_root, "reports", "phase2_benchmarks", "scene_structure_profile.json")
        if os.path.isfile(cand):
            return cls.from_json(cand)
        return cls()
