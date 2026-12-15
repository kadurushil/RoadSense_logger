"""
Synthesizes Phase 1 empirical analyzer outputs into the compact, firmware-bound
`radar_sensor_profile.json` (~3 KB of parametric equations + 1D LUTs) consumed identically
by Phase 2 (`tools/radar_perception_core/`) and Phase 3 (Android Kotlin `RadarSensorProfile.kt`).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from .session_reader import AlignedSession
from .vision_radar_profiler import RANGE_BINS, VisionProfilerSummary


def build_radar_sensor_profile(
    sessions: Sequence[AlignedSession],
    z_res: Dict[str, Any],
    jitter_res: Dict[str, Any],
    rcs_res: Dict[str, Any],
    clutter_res: Dict[str, Any],
    multipath_res: Dict[str, Any],
    ego_res: Dict[str, Any],
    vision_summary: Optional[VisionProfilerSummary] = None,
) -> Dict[str, Any]:
    """Builds the canonical version-locked `radar_sensor_profile.json` dictionary."""
    # Extract firmware versions (first non-empty TLV 7 found)
    dss_ver, mss_ver, trk_ver = "unknown", "unknown", "unknown"
    q_formats: List[int] = []
    for s in sessions:
        if s.dss_version and dss_ver == "unknown":
            dss_ver, mss_ver, trk_ver = s.dss_version, s.mss_version, s.tracking_version
        for rf in s.radar_frames[:20]:
            q_formats.append(rf.xyz_q_format)
    dominant_q = int(np.median(q_formats)) if q_formats else 7

    # Polar noise parameters grounded in standstill cell tracking
    sigma_r = float(jitter_res.get("cell_sigma_r_m", {}).get("p50", 0.16)) or 0.16
    sigma_az = float(jitter_res.get("cell_sigma_az_deg", {}).get("p50", 1.2)) or 1.2
    sigma_vr = float(jitter_res.get("cell_sigma_vr_mps", {}).get("p50", 0.12)) or 0.12
    dop_99p5 = float(jitter_res.get("abs_doppler_distribution", {}).get("p99p5_mps", 0.35)) or 0.35
    # Guard reasonable physical bounds
    sigma_r = round(float(np.clip(sigma_r, 0.05, 0.60)), 4)
    sigma_az = round(float(np.clip(sigma_az, 0.4, 4.0)), 4)
    sigma_vr = round(float(np.clip(sigma_vr, 0.05, 0.40)), 4)
    static_dop_floor = round(float(np.clip(max(dop_99p5, 3.0 * sigma_vr), 0.18, 0.65)), 4)

    # Moving world-vr static residual threshold (from CAN-compensated static scene)
    world_res_p95 = float(ego_res.get("static_world_vr_residual", {}).get("abs_p95_mps", 0.55)) or 0.55
    moving_static_vr_gate = round(float(np.clip(world_res_p95, 0.35, 1.10)), 4)

    # Clutter / RCS bounds derived from Vision-matched vs in-FOV unmatched distributions
    v_classes = clutter_res.get("vision_classes", {})
    clut_rcs_p50 = float(v_classes.get("in_fov_unmatched", {}).get("rcs_raw_db", {}).get("p50", 58.0)) or 58.0
    car_rcs_p25 = float(v_classes.get("car", {}).get("rcs_raw_db", {}).get("p25", 64.0)) or 64.0
    truck_rcs_p75 = float(v_classes.get("truck_bus", {}).get("rcs_raw_db", {}).get("p75", 82.0)) or 82.0

    # Multipath delta-SNR threshold from empirical sidelobe P75 (clamped to safe 10..18 dB)
    sl_p75 = float(multipath_res.get("sidelobe_candidate_dsnr_db", {}).get("p75", 13.0)) or 13.0
    sidelobe_dsnr_min = round(float(np.clip(sl_p75, 10.0, 18.0)), 2)

    # Compact Class x Range Prior LUT (4 range bins x 4 object classes)
    range_priors_lut: Dict[str, Dict[str, Any]] = {}
    if vision_summary is not None and vision_summary.class_x_range_matrix:
        for cls_grp in ("truck_bus", "car", "two_wheeler", "person"):
            cls_bins = vision_summary.class_x_range_matrix.get(cls_grp, {})
            range_priors_lut[cls_grp] = {}
            for rlbl, _, _ in RANGE_BINS:
                cell = cls_bins.get(rlbl, {})
                if cell.get("instance_count", 0) >= 5:
                    range_priors_lut[cls_grp][rlbl] = {
                        "n_instances": int(cell["instance_count"]),
                        "num_points_p50": cell["num_points"]["p50"],
                        "rcs_raw_p25": cell["rcs_raw_mean"]["p25"],
                        "rcs_raw_p50": cell["rcs_raw_mean"]["p50"],
                        "rcs_raw_p75": cell["rcs_raw_mean"]["p75"],
                        "extent_xy_p50_m": cell["extent_xy_m"]["p50"],
                        "snr_std_p50_db": cell["snr_std"]["p50"],
                    }

    return {
        "schema_version": "1.0",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "sensor": "TI_AWR1843BOOST_CustomMRR",
        "firmware_binding": {
            "dss_version": dss_ver,
            "mss_version": mss_ver,
            "tracking_version": trk_ver,
            "dominant_xyz_q_format": dominant_q,
            "quantization_step_m": round(1.0 / float(1 << dominant_q), 6),
        },
        "provenance": {
            "num_sessions": len(sessions),
            "sessions": [s.session_id for s in sessions],
            "vision_matched_sessions": vision_summary.sessions_with_vision if vision_summary else [],
            "total_radar_frames": int(sum(len(s.radar_frames) for s in sessions)),
        },
        "polar_noise_model": {
            "sigma_r_m": sigma_r,
            "sigma_theta_deg_boresight": sigma_az,
            "sigma_theta_sec2_coeff": 1.0,
            "sigma_vr_mps_floor": sigma_vr,
            "static_doppler_99p5_mps": static_dop_floor,
            "moving_world_vr_static_gate_mps": moving_static_vr_gate,
        },
        "z_trust_model": {
            "sigma_z0_m": z_res["fit_sigma_z0_m"],
            "sigma_z_per_meter_range": z_res["fit_sigma_z_per_meter"],
            "reliable_max_range_m": z_res["recommended_reliable_max_range_m"],
            "overhead_z_min_m": 2.4,
            "ground_z_max_m": 2.1,
            "use_z_in_dbscan": False,
        },
        "antenna_rcs_model": {
            "azimuth_grid_deg": rcs_res["azimuth_grid_deg"],
            "two_way_gain_lut_db": rcs_res["two_way_gain_lut_db"],
            "fit_k_az_db_per_rad2": rcs_res["fit_k_az_db_per_rad2"],
            "boresight_ref_rcs_db": rcs_res["boresight_ref_rcs_db"],
            "empirical_snr_vs_log10r_slope_db_per_dec": rcs_res["boresight_snr_vs_log10r_slope_db_per_dec"],
            "rcs_foliage_upper_db": round(min(clut_rcs_p50, car_rcs_p25), 2),
            "rcs_signboard_specular_db": round(max(truck_rcs_p75, 80.0), 2),
            "foliage_snr_temp_std_min_db": round(
                float(np.clip(jitter_res.get("cell_sigma_snr_db", {}).get("p75", 3.2) or 3.2, 2.0, 6.0)), 2
            ),
            "foliage_micro_doppler_min_mps": round(max(0.08, sigma_vr * 0.8), 3),
        },
        "multipath_gates": {
            "sidelobe_dr_m": 0.8,
            "sidelobe_dvr_mps": 0.35,
            "sidelobe_min_daz_deg": 8.0,
            "sidelobe_min_dsnr_db": sidelobe_dsnr_min,
            "double_bounce_dr_m": 1.5,
            "double_bounce_dvr_mps": 0.6,
            "double_bounce_max_daz_deg": 6.0,
            "wake_behind_min_m": 1.0,
            "wake_behind_max_m": 7.0,
            "wake_max_daz_deg": 3.5,
            "wake_min_dsnr_db": 6.0,
        },
        "class_x_range_priors_lut": range_priors_lut,
    }
