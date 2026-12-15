"""
Seven Physics Analyzers for TI AWR1843BOOST Point-Cloud Characterization (Plan #131, Phase 1).

1. analyze_z_trust_vs_range      : Empirical sigma_z(R) curve, reliable Z cutoff, 3D DBSCAN shattering audit.
2. analyze_standstill_jitter     : Empirical standstill Doppler & spatial jitter vs. onboard 0.05 m/s gate.
3. analyze_rcs_and_antenna_pattern: Empirical 5-deg azimuth gain roll-off LUT 2*G(theta) & R^-4 scaling check.
4. analyze_clutter_zoo           : Vehicle/VRU vs. In-FOV Clutter & optional Test 3 controlled clip separability.
5. analyze_multipath_signatures  : Azimuth sidelobe, double-bounce, trailing wake geometry & row-filter audit.
6. analyze_ego_motion_and_residuals: Pure-Radar RANSAC & Phone IMU gyro vs. TLV 5 VCU CAN + world-vr residuals.
7. audit_onboard_tlv3_failures   : Onboard TLV 3 standstill dropout, Vision recall, FP rate & track churn.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .projection import compute_reliable_camera_fov_mask
from .session_reader import AlignedSession, RadarFrameRecord
from .vision_radar_profiler import VisionProfilerSummary, _percentiles


def _is_standstill_frame(rf: RadarFrameRecord) -> Tuple[bool, str]:
    """Determines whether a frame is strictly at standstill using best available sensor tier."""
    if rf.can_valid and math.isfinite(rf.can_speed_mps):
        return abs(rf.can_speed_mps) < 0.12, "can"
    if math.isfinite(rf.gnss_speed_mps) and math.isfinite(rf.phone_gyro_norm_radps):
        return (rf.gnss_speed_mps < 0.25 and rf.phone_gyro_norm_radps < 0.04), "gnss_imu"
    if len(rf.points) >= 6:
        med_abs_vr = float(np.median(np.abs(rf.points["doppler"])))
        if math.isfinite(rf.phone_gyro_norm_radps):
            return (med_abs_vr < 0.08 and rf.phone_gyro_norm_radps < 0.03), "radar_imu"
        return med_abs_vr < 0.06, "radar_only"
    return False, "unknown"


# ---------------------------------------------------------------------------
# 1. Z-Axis Trust Curve vs. Range & 3D DBSCAN Shattering Audit
# ---------------------------------------------------------------------------
def analyze_z_trust_vs_range(
    sessions: Sequence[AlignedSession],
    vision_summary: Optional[VisionProfilerSummary] = None,
) -> Dict[str, Any]:
    """Fits empirical sigma_z(R) across 5 m range bins and quantifies far-field Z-scatter."""
    bin_edges = np.arange(0.0, 85.0, 5.0)
    z_by_bin: List[List[np.ndarray]] = [[] for _ in range(len(bin_edges) - 1)]

    # Also measure general 2D-close pairs shattered by 3D dz^2 evenly across all sessions
    gen_2d_pairs = 0
    gen_3d_shattered = 0
    per_sess_budget = max(20, 3000 // max(len(sessions), 1))

    for sess in sessions:
        step = max(1, len(sess.radar_frames) // per_sess_budget)
        sess_sampled = 0
        for idx, rf in enumerate(sess.radar_frames):
            pts = rf.points
            if len(pts) == 0:
                continue
            xr = pts["x"].astype(np.float64)
            yr = pts["y"].astype(np.float64)
            zr = pts["z"].astype(np.float64)
            rr = np.hypot(xr, yr)

            b_idx = np.digitize(rr, bin_edges) - 1
            for bi in range(len(z_by_bin)):
                m = b_idx == bi
                if np.any(m):
                    z_by_bin[bi].append(zr[m])

            if idx % step == 0 and len(pts) >= 4 and sess_sampled < per_sess_budget:
                sess_sampled += 1
                vr = pts["doppler"].astype(np.float64)
                # Cap at 120 points per frame for O(N^2) pair audit
                k = min(len(pts), 120)
                dx = xr[:k, None] - xr[None, :k]
                dy = yr[:k, None] - yr[None, :k]
                dz = zr[:k, None] - zr[None, :k]
                dv = np.abs(vr[:k, None] - vr[None, :k])
                tri = np.triu_indices(k, k=1)
                d2_sq = dx[tri] ** 2 + dy[tri] ** 2
                d3_sq = d2_sq + dz[tri] ** 2
                close_2d = (d2_sq <= 9.0) & (dv[tri] <= 1.0)
                c2 = int(np.sum(close_2d))
                if c2 > 0:
                    gen_2d_pairs += c2
                    gen_3d_shattered += int(np.sum(close_2d & (d3_sq > 9.0)))

    bins_out: List[Dict[str, Any]] = []
    fit_r: List[float] = []
    fit_sig: List[float] = []
    fit_w: List[float] = []

    for bi in range(len(z_by_bin)):
        lo, hi = float(bin_edges[bi]), float(bin_edges[bi + 1])
        r_mid = 0.5 * (lo + hi)
        if not z_by_bin[bi]:
            bins_out.append({"range_min_m": lo, "range_max_m": hi, "range_mid_m": r_mid, "count": 0})
            continue
        arr = np.concatenate(z_by_bin[bi])
        q25, q50, q75 = np.percentile(arr, [25, 50, 75])
        iqr = float(q75 - q25)
        robust_sigma = iqr / 1.3489795
        std_val = float(np.std(arr))
        p95_abs = float(np.percentile(np.abs(arr), 95))
        frac_gt_2p5 = float(np.mean(np.abs(arr) > 2.5))
        bins_out.append(
            {
                "range_min_m": lo,
                "range_max_m": hi,
                "range_mid_m": r_mid,
                "count": int(arr.size),
                "z_mean_m": round(float(np.mean(arr)), 4),
                "z_median_m": round(float(q50), 4),
                "z_std_m": round(std_val, 4),
                "z_iqr_m": round(iqr, 4),
                "z_robust_sigma_m": round(robust_sigma, 4),
                "z_p95_abs_m": round(p95_abs, 4),
                "frac_abs_z_gt_2p5m": round(frac_gt_2p5, 4),
            }
        )
        if arr.size >= 50 and r_mid >= 5.0:
            fit_r.append(r_mid)
            fit_sig.append(robust_sigma if robust_sigma > 0.05 else std_val)
            fit_w.append(math.sqrt(float(arr.size)))

    # Weighted linear fit: sigma_z(R) = sigma_z0 + k_z * R
    sigma_z0 = 0.25
    k_z = 0.08
    if len(fit_r) >= 3:
        r_arr = np.asarray(fit_r, dtype=np.float64)
        s_arr = np.asarray(fit_sig, dtype=np.float64)
        w_arr = np.asarray(fit_w, dtype=np.float64)
        A = np.column_stack([np.ones_like(r_arr), r_arr])
        Aw = A * w_arr[:, None]
        sw = s_arr * w_arr
        coef, *_ = np.linalg.lstsq(Aw, sw, rcond=None)
        sigma_z0 = max(0.05, float(coef[0]))
        k_z = max(0.005, float(coef[1]))

    # Reliable Z-trust cutoff: range where fitted sigma_z(R) exceeds 1.5 m (clamped 10..35 m)
    reliable_max_r = (1.5 - sigma_z0) / max(k_z, 1e-4)
    reliable_max_r = float(np.clip(reliable_max_r, 10.0, 35.0))

    vis_pairs = vision_summary.same_obj_2d_pairs if vision_summary else 0
    vis_shat = vision_summary.same_obj_3d_shattered_pairs if vision_summary else 0

    return {
        "bins": bins_out,
        "fit_sigma_z0_m": round(sigma_z0, 4),
        "fit_sigma_z_per_meter": round(k_z, 5),
        "recommended_reliable_max_range_m": round(reliable_max_r, 2),
        "general_2d_close_pairs": gen_2d_pairs,
        "general_3d_shattered_pairs": gen_3d_shattered,
        "general_3d_shatter_pct": round(100.0 * gen_3d_shattered / max(gen_2d_pairs, 1), 2),
        "vision_same_obj_2d_pairs": vis_pairs,
        "vision_same_obj_3d_shattered_pairs": vis_shat,
        "vision_same_obj_shatter_pct": round(100.0 * vis_shat / max(vis_pairs, 1), 2),
        "vision_shatter_by_range": vision_summary.same_obj_shatter_by_range if vision_summary else {},
    }


# ---------------------------------------------------------------------------
# 2. Standstill Jitter & Phantom Doppler Analyzer
# ---------------------------------------------------------------------------
def analyze_standstill_jitter(sessions: Sequence[AlignedSession]) -> Dict[str, Any]:
    """Measures empirical Doppler, range, azimuth, and SNR jitter during ego standstill."""
    standstill_frames_total = 0
    standstill_segments = 0
    source_counts: Dict[str, int] = defaultdict(int)

    all_abs_doppler: List[float] = []
    cell_vr_stds: List[float] = []
    cell_r_stds: List[float] = []
    cell_az_stds: List[float] = []
    cell_xy_stds: List[float] = []
    cell_snr_stds: List[float] = []
    all_points_standstill = 0
    pts_gt_0p05 = 0
    pts_gt_0p15 = 0
    pts_gt_0p30 = 0

    for sess in sessions:
        flags: List[bool] = []
        for rf in sess.radar_frames:
            is_ss, src = _is_standstill_frame(rf)
            flags.append(is_ss)
            if is_ss:
                source_counts[src] += 1

        # Extract contiguous standstill runs of >= 15 frames (0.75 s)
        n = len(flags)
        i = 0
        while i < n:
            if not flags[i]:
                i += 1
                continue
            j = i
            while j < n and flags[j]:
                j += 1
            if j - i >= 15:
                standstill_segments += 1
                standstill_frames_total += j - i
                # Track reflectors in fine polar cells (0.5 m x 2.0 deg) across this run (cap 200 frames/run)
                cells: Dict[Tuple[int, int], List[Tuple[float, float, float, float, float, float]]] = defaultdict(list)
                for k in range(i, min(j, i + 200)):
                    pts = sess.radar_frames[k].points
                    if len(pts) == 0:
                        continue
                    xr = pts["x"].astype(np.float64)
                    yr = pts["y"].astype(np.float64)
                    vr = pts["doppler"].astype(np.float64)
                    snr = pts["snr_db"].astype(np.float64)
                    rr = np.hypot(xr, yr)
                    az = np.degrees(np.arctan2(xr, np.maximum(yr, 1e-3)))

                    # Restrict to plausible static scene (|vr| < 2.0 m/s to exclude fast passing cars while stopped)
                    static_band = (rr >= 1.5) & (rr <= 75.0) & (np.abs(vr) < 2.0)
                    if not np.any(static_band):
                        continue
                    abs_vr = np.abs(vr[static_band])
                    all_points_standstill += int(abs_vr.size)
                    pts_gt_0p05 += int(np.sum(abs_vr > 0.05))
                    pts_gt_0p15 += int(np.sum(abs_vr > 0.15))
                    pts_gt_0p30 += int(np.sum(abs_vr > 0.30))
                    if len(all_abs_doppler) < 150_000:
                        all_abs_doppler.extend(abs_vr.tolist())

                    for p_i in np.flatnonzero(static_band):
                        key = (int(rr[p_i] / 0.5), int(math.floor(az[p_i] / 2.0)))
                        cells[key].append(
                            (float(rr[p_i]), float(az[p_i]), float(vr[p_i]), float(xr[p_i]), float(yr[p_i]), float(snr[p_i]))
                        )

                for vals in cells.values():
                    if len(vals) >= 8:
                        arr = np.asarray(vals, dtype=np.float64)
                        # Reject cells that contain a genuinely moving passerby (mean |vr| > 0.6)
                        if abs(float(np.mean(arr[:, 2]))) > 0.6:
                            continue
                        cell_r_stds.append(float(np.std(arr[:, 0])))
                        cell_az_stds.append(float(np.std(arr[:, 1])))
                        cell_vr_stds.append(float(np.std(arr[:, 2])))
                        cell_xy_stds.append(float(math.hypot(np.std(arr[:, 3]), np.std(arr[:, 4]))))
                        cell_snr_stds.append(float(np.std(arr[:, 5])))
            i = j

    dop_arr = np.asarray(all_abs_doppler, dtype=np.float64) if all_abs_doppler else np.empty(0)
    if dop_arr.size > 0:
        q = np.percentile(dop_arr, [50, 90, 95, 99, 99.5])
        dop_stats = {
            "p50_mps": round(float(q[0]), 4),
            "p90_mps": round(float(q[1]), 4),
            "p95_mps": round(float(q[2]), 4),
            "p99_mps": round(float(q[3]), 4),
            "p99p5_mps": round(float(q[4]), 4),
            "std_mps": round(float(np.std(dop_arr)), 4),
        }
    else:
        dop_stats = {"p50_mps": 0.0, "p90_mps": 0.0, "p95_mps": 0.0, "p99_mps": 0.0, "p99p5_mps": 0.35, "std_mps": 0.12}

    return {
        "standstill_segments": standstill_segments,
        "standstill_frames_total": standstill_frames_total,
        "standstill_source_counts": dict(source_counts),
        "total_standstill_points": all_points_standstill,
        "pct_gt_onboard_0p05_mps": round(100.0 * pts_gt_0p05 / max(all_points_standstill, 1), 2),
        "pct_gt_0p15_mps": round(100.0 * pts_gt_0p15 / max(all_points_standstill, 1), 2),
        "pct_gt_0p30_mps": round(100.0 * pts_gt_0p30 / max(all_points_standstill, 1), 2),
        "abs_doppler_distribution": dop_stats,
        "tracked_static_cells_count": len(cell_vr_stds),
        "cell_sigma_r_m": _percentiles(cell_r_stds),
        "cell_sigma_az_deg": _percentiles(cell_az_stds),
        "cell_sigma_vr_mps": _percentiles(cell_vr_stds),
        "cell_sigma_xy_m": _percentiles(cell_xy_stds),
        "cell_sigma_snr_db": _percentiles(cell_snr_stds),
    }


# ---------------------------------------------------------------------------
# 3. Antenna Azimuth Gain Roll-Off LUT & R^-4 RCS Scaling
# ---------------------------------------------------------------------------
def analyze_rcs_and_antenna_pattern(sessions: Sequence[AlignedSession]) -> Dict[str, Any]:
    """Fits empirical 5-deg azimuth roll-off LUT 2*G(theta) and checks R^-4 SNR slope."""
    az_grid = np.arange(-60.0, 65.0, 5.0)  # 25 grid points: -60, -55, ..., +60
    az_bins: List[List[float]] = [[] for _ in range(len(az_grid))]

    log_r_samples: List[float] = []
    snr_samples: List[float] = []

    for sess in sessions:
        step = max(1, len(sess.radar_frames) // 350)
        for idx in range(0, len(sess.radar_frames), step):
            pts = sess.radar_frames[idx].points
            if len(pts) == 0:
                continue
            xr = pts["x"].astype(np.float64)
            yr = pts["y"].astype(np.float64)
            snr = pts["snr_db"].astype(np.float64)
            rr = np.hypot(xr, yr)
            az = np.degrees(np.arctan2(xr, np.maximum(yr, 1e-3)))

            # Mid-range band [8..45 m] avoids near-field saturation & far-field CFAR floor
            mid = (rr >= 8.0) & (rr <= 45.0) & (np.abs(az) <= 62.5)
            if np.any(mid):
                rcs_raw = snr[mid] + 40.0 * np.log10(rr[mid])
                bin_i = np.clip(np.round((az[mid] + 60.0) / 5.0).astype(int), 0, len(az_grid) - 1)
                for b_val, rcs_v in zip(bin_i.tolist(), rcs_raw.tolist()):
                    if len(az_bins[b_val]) < 20_000:
                        az_bins[b_val].append(rcs_v)

            # Boresight SNR vs log10(R) check
            bore = (rr >= 4.0) & (rr <= 70.0) & (np.abs(az) <= 12.0)
            if np.any(bore) and len(log_r_samples) < 120_000:
                log_r_samples.extend(np.log10(rr[bore]).tolist())
                snr_samples.extend(snr[bore].tolist())

    medians = np.full(len(az_grid), np.nan, dtype=np.float64)
    counts = np.zeros(len(az_grid), dtype=int)
    for i, vals in enumerate(az_bins):
        counts[i] = len(vals)
        if len(vals) >= 25:
            medians[i] = float(np.median(vals))

    # Boresight reference: median over [-5, 0, +5 deg] (indices 11, 12, 13)
    bore_vals = medians[11:14]
    bore_ref = float(np.nanmedian(bore_vals)) if np.any(np.isfinite(bore_vals)) else 60.0
    rel_gain = medians - bore_ref

    # Fit symmetric quadratic roll-off 2*G(theta) = -k_az * theta_rad^2 (clamped <= 0 dB)
    valid = np.isfinite(rel_gain) & (counts >= 40)
    k_az = 10.0
    if int(np.sum(valid)) >= 5:
        th_rad = np.radians(az_grid[valid])
        y_g = np.minimum(rel_gain[valid], 0.0)
        denom = float(np.sum(th_rad ** 4))
        if denom > 1e-6:
            k_az = float(np.clip(-np.sum((th_rad ** 2) * y_g) / denom, 0.0, 35.0))

    # Build smooth 25-point LUT (empirical where well-sampled, fallback to quadratic fit)
    lut_db: List[float] = []
    for i, th_deg in enumerate(az_grid):
        th_rad = math.radians(float(th_deg))
        quad_val = -k_az * (th_rad ** 2)
        if np.isfinite(rel_gain[i]) and counts[i] >= 80:
            # Clamp to <= 0.5 dB so minor sample asymmetry doesn't inflate gain off-boresight
            val = float(np.clip(rel_gain[i], -25.0, 0.5))
        else:
            val = quad_val
        lut_db.append(round(val, 3))

    # Check empirical SNR vs log10(R) slope
    r_slope_db_per_dec = -40.0
    if len(log_r_samples) >= 50:
        lr = np.asarray(log_r_samples, dtype=np.float64)
        sn = np.asarray(snr_samples, dtype=np.float64)
        A = np.column_stack([np.ones_like(lr), lr])
        coef, *_ = np.linalg.lstsq(A, sn, rcond=None)
        r_slope_db_per_dec = float(coef[1])

    return {
        "azimuth_grid_deg": [float(a) for a in az_grid],
        "bin_counts": [int(c) for c in counts],
        "empirical_rel_gain_db": [None if not np.isfinite(v) else round(float(v), 3) for v in rel_gain],
        "two_way_gain_lut_db": lut_db,
        "boresight_ref_rcs_db": round(bore_ref, 3),
        "fit_k_az_db_per_rad2": round(k_az, 3),
        "boresight_snr_vs_log10r_slope_db_per_dec": round(r_slope_db_per_dec, 2),
    }


# ---------------------------------------------------------------------------
# 4. Clutter Zoo Feature Separability (Vision-Matched vs. Unmatched & Labeled Clips)
# ---------------------------------------------------------------------------
def _fisher_ratio(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) < 10 or len(b) < 10:
        return 0.0
    aa = np.asarray(a, dtype=np.float64)
    bb = np.asarray(b, dtype=np.float64)
    denom = float(np.var(aa) + np.var(bb))
    if denom < 1e-9:
        return 0.0
    return float(((np.mean(aa) - np.mean(bb)) ** 2) / denom)


def analyze_clutter_zoo(
    vision_summary: Optional[VisionProfilerSummary],
    labeled_clutter_sessions: Optional[Dict[str, List[AlignedSession]]] = None,
) -> Dict[str, Any]:
    """Quantifies feature distributions and vehicle-vs-clutter separability."""
    out: Dict[str, Any] = {"vision_classes": {}, "controlled_clips": {}, "separability_fisher": {}}

    if vision_summary is not None:
        veh_rcs: List[float] = []
        veh_snr: List[float] = []
        veh_abs_z: List[float] = []
        for cls_name, pool in vision_summary.point_features_by_class.items():
            out["vision_classes"][cls_name] = {
                "point_samples": len(pool["snr"]),
                "snr_db": _percentiles(pool["snr"]),
                "rcs_raw_db": _percentiles(pool["rcs_raw"]),
                "abs_z_m": _percentiles([abs(v) for v in pool["z"]]),
                "abs_az_deg": _percentiles([abs(v) for v in pool["az_deg"]]),
            }
            if cls_name in ("car", "truck_bus"):
                veh_rcs.extend(pool["rcs_raw"])
                veh_snr.extend(pool["snr"])
                veh_abs_z.extend([abs(v) for v in pool["z"]])

        clut_pool = vision_summary.point_features_by_class.get("in_fov_unmatched", {})
        if clut_pool and clut_pool.get("snr"):
            out["separability_fisher"] = {
                "rcs_raw_db": round(_fisher_ratio(veh_rcs, clut_pool["rcs_raw"]), 4),
                "snr_db": round(_fisher_ratio(veh_snr, clut_pool["snr"]), 4),
                "abs_z_m": round(_fisher_ratio(veh_abs_z, [abs(v) for v in clut_pool["z"]]), 4),
            }

    if labeled_clutter_sessions:
        for label, sess_list in labeled_clutter_sessions.items():
            rcs_all: List[float] = []
            snr_all: List[float] = []
            z_all: List[float] = []
            dop_all: List[float] = []
            npts_per_frame: List[float] = []
            for sess in sess_list:
                for rf in sess.radar_frames:
                    pts = rf.points
                    npts_per_frame.append(float(len(pts)))
                    if len(pts) == 0:
                        continue
                    rr = np.hypot(pts["x"].astype(np.float64), pts["y"].astype(np.float64))
                    snr = pts["snr_db"].astype(np.float64)
                    rcs_all.extend((snr + 40.0 * np.log10(np.maximum(rr, 1.0))).tolist())
                    snr_all.extend(snr.tolist())
                    z_all.extend(pts["z"].astype(np.float64).tolist())
                    dop_all.extend(np.abs(pts["doppler"].astype(np.float64)).tolist())
            out["controlled_clips"][label] = {
                "num_sessions": len(sess_list),
                "points_per_frame": _percentiles(npts_per_frame),
                "snr_db": _percentiles(snr_all),
                "rcs_raw_db": _percentiles(rcs_all),
                "z_m": _percentiles(z_all),
                "abs_doppler_mps": _percentiles(dop_all),
            }

    return out


# ---------------------------------------------------------------------------
# 5. Multipath & Ghosting Geometry Signatures
# ---------------------------------------------------------------------------
def analyze_multipath_signatures(
    sessions: Sequence[AlignedSession],
    vision_summary: Optional[VisionProfilerSummary] = None,
) -> Dict[str, Any]:
    """Scans point pairs for sidelobe, double-bounce, and trailing-wake multipath signatures."""
    sidelobe_dsnr: List[float] = []
    double_bounce_dsnr: List[float] = []
    wake_dsnr: List[float] = []
    frames_scanned = 0
    total_points = 0

    for sess in sessions:
        step = max(1, len(sess.radar_frames) // 250)
        for idx in range(0, len(sess.radar_frames), step):
            if frames_scanned >= 2500:
                break
            pts = sess.radar_frames[idx].points
            n = len(pts)
            if n < 3:
                continue
            frames_scanned += 1
            total_points += n
            k = min(n, 100)
            xr = pts["x"][:k].astype(np.float64)
            yr = pts["y"][:k].astype(np.float64)
            vr = pts["doppler"][:k].astype(np.float64)
            snr = pts["snr_db"][:k].astype(np.float64)
            rr = np.hypot(xr, yr)
            az = np.degrees(np.arctan2(xr, np.maximum(yr, 1e-3)))

            dr = np.abs(rr[:, None] - rr[None, :])
            dv = np.abs(vr[:, None] - vr[None, :])
            daz = np.abs(az[:, None] - az[None, :])
            dsnr = snr[:, None] - snr[None, :]  # positive when i is stronger than j

            # 1) Azimuth sidelobe candidates: same range (<0.8m), same Doppler (<0.35m/s), separated az (>8 deg)
            sl_mask = (dr < 0.8) & (dv < 0.35) & (daz > 8.0) & (dsnr > 3.0)
            if np.any(sl_mask):
                sidelobe_dsnr.extend(dsnr[sl_mask].tolist()[:200])

            # 2) Double-bounce candidates: R_j ~ 2*R_i, v_j ~ 2*v_i, same azimuth (<6 deg), j weaker
            r_diff_2x = np.abs(rr[None, :] - 2.0 * rr[:, None])
            v_diff_2x = np.abs(vr[None, :] - 2.0 * vr[:, None])
            db_mask = (
                (rr[:, None] >= 3.0)
                & (rr[:, None] <= 35.0)
                & (r_diff_2x < 1.5)
                & (v_diff_2x < 0.6)
                & (daz < 6.0)
                & (dsnr > 3.0)
            )
            if np.any(db_mask):
                double_bounce_dsnr.extend(dsnr[db_mask].tolist()[:100])

            # 3) Trailing wake behind strong target: R_j - R_i in [1.0, 7.0]m, same az (<3.5 deg), same Doppler (<0.5)
            r_behind = rr[None, :] - rr[:, None]
            wk_mask = (
                (r_behind >= 1.0)
                & (r_behind <= 7.0)
                & (daz < 3.5)
                & (dv < 0.5)
                & (dsnr > 6.0)
            )
            if np.any(wk_mask):
                wake_dsnr.extend(dsnr[wk_mask].tolist()[:100])

    row_pairs = vision_summary.row_filter_pairs_checked if vision_summary else 0
    row_del = vision_summary.row_filter_false_deletions if vision_summary else 0

    return {
        "frames_scanned": frames_scanned,
        "points_scanned": total_points,
        "sidelobe_candidate_dsnr_db": _percentiles(sidelobe_dsnr),
        "double_bounce_candidate_dsnr_db": _percentiles(double_bounce_dsnr),
        "trailing_wake_candidate_dsnr_db": _percentiles(wake_dsnr),
        "onboard_row_filter_same_row_real_pairs": row_pairs,
        "onboard_row_filter_false_deletions": row_del,
        "onboard_row_filter_false_deletion_pct": round(100.0 * row_del / max(row_pairs, 1), 2),
    }


# ---------------------------------------------------------------------------
# 6. Ego-Motion Tier Validation (Pure-Radar RANSAC & Phone IMU vs. VCU CAN)
# ---------------------------------------------------------------------------
def _estimate_ego_doppler_ransac(
    xr: np.ndarray,
    yr: np.ndarray,
    vr: np.ndarray,
    inlier_thresh: float = 0.5,
    rng: Optional[np.random.Generator] = None,
) -> Tuple[float, float, float]:
    """
    Fast pure-radar Doppler RANSAC estimating (vx_ego_right, vy_ego_fwd, inlier_ratio)
    from static environment equation: v_r = -(vx * sin(th) + vy * cos(th)).
    """
    n = xr.size
    if n < 4:
        return 0.0, 0.0, 0.0
    rr = np.hypot(xr, yr)
    ok = rr > 1.5
    if int(np.sum(ok)) < 4:
        return 0.0, 0.0, 0.0
    ux = xr[ok] / rr[ok]
    uy = yr[ok] / rr[ok]
    v = vr[ok]
    m = v.size

    # Fast 1D forward-only seed (vx = 0): vy = median(-v / uy) where uy > 0.35
    fwd_mask = uy > 0.35
    best_vy = float(np.median(-v[fwd_mask] / uy[fwd_mask])) if np.any(fwd_mask) else 0.0
    best_vx = 0.0
    best_inl = np.abs(v + best_vy * uy) < inlier_thresh
    best_cnt = int(np.sum(best_inl))

    if rng is None:
        rng = np.random.default_rng(42)

    # 2-point RANSAC iterations with lateral Tikhonov regularization
    for _ in range(25):
        i, j = int(rng.integers(0, m)), int(rng.integers(0, m))
        if i == j:
            continue
        det = ux[i] * uy[j] - ux[j] * uy[i]
        if abs(det) < 0.15:  # require >= ~8.6 deg angular separation
            continue
        cand_vx = (-v[i] * uy[j] + v[j] * uy[i]) / det
        cand_vy = (-ux[i] * v[j] + ux[j] * v[i]) / det
        if abs(cand_vx) > 5.0 or abs(cand_vy) > 45.0:
            continue
        inl = np.abs(v + cand_vx * ux + cand_vy * uy) < inlier_thresh
        cnt = int(np.sum(inl))
        if cnt > best_cnt:
            best_cnt = cnt
            best_inl = inl
            best_vx, best_vy = cand_vx, cand_vy

    # Tikhonov-regularized LSQ refinement on consensus inliers
    if best_cnt >= 3:
        H = np.column_stack([-ux[best_inl], -uy[best_inl]])
        reg = np.diag([1.5, 0.01])
        sol = np.linalg.solve(H.T @ H + reg, H.T @ v[best_inl])
        best_vx, best_vy = float(sol[0]), float(sol[1])
        best_cnt = int(np.sum(np.abs(v + best_vx * ux + best_vy * uy) < inlier_thresh))

    return best_vx, best_vy, float(best_cnt) / float(m)


def analyze_ego_motion_and_residuals(sessions: Sequence[AlignedSession]) -> Dict[str, Any]:
    """Benchmarks Pure-Radar RANSAC & Phone IMU gyro against TLV 5 VCU CAN and profiles static residuals."""
    rng = np.random.default_rng(131)
    can_speed_errs: List[float] = []
    can_moving_errs: List[float] = []
    gyro_pairs: List[Tuple[float, float]] = []
    world_vr_residuals: List[float] = []
    frames_with_can = 0

    for sess in sessions:
        step = max(1, len(sess.radar_frames) // 500)
        for idx in range(0, len(sess.radar_frames), step):
            rf = sess.radar_frames[idx]
            if not rf.can_valid or not math.isfinite(rf.can_speed_mps):
                continue
            frames_with_can += 1
            pts = rf.points
            if len(pts) >= 6:
                xr = pts["x"].astype(np.float64)
                yr = pts["y"].astype(np.float64)
                vr = pts["doppler"].astype(np.float64)
                vx_r, vy_r, ratio = _estimate_ego_doppler_ransac(xr, yr, vr, rng=rng)
                if ratio >= 0.35:
                    err = abs(vy_r - rf.can_speed_mps)
                    can_speed_errs.append(err)
                    if abs(rf.can_speed_mps) >= 1.0:
                        can_moving_errs.append(err)

                # World radial residual using authoritative CAN forward speed (vx_ego = 0)
                rr = np.hypot(xr, yr)
                ok = rr > 1.5
                if np.any(ok) and len(world_vr_residuals) < 150_000:
                    res = vr[ok] + rf.can_speed_mps * (yr[ok] / rr[ok])
                    # Static-scene core residuals (|res| < 2.5 m/s)
                    core = np.abs(res) < 2.5
                    if np.any(core):
                        world_vr_residuals.extend(res[core].tolist())

            if math.isfinite(rf.can_yaw_rate_radps) and math.isfinite(rf.phone_yaw_rate_radps):
                gyro_pairs.append((rf.can_yaw_rate_radps, rf.phone_yaw_rate_radps))

    gyro_summary: Dict[str, Any] = {"paired_samples": len(gyro_pairs)}
    if len(gyro_pairs) >= 20:
        g_arr = np.asarray(gyro_pairs, dtype=np.float64)
        c_y, p_y = g_arr[:, 0], g_arr[:, 1]
        corr = float(np.corrcoef(c_y, p_y)[0, 1]) if (np.std(c_y) > 1e-4 and np.std(p_y) > 1e-4) else 0.0
        sign = 1.0 if corr >= 0 else -1.0
        mae = float(np.mean(np.abs(c_y - sign * p_y)))
        gyro_summary.update(
            {
                "pearson_corr": round(corr, 4),
                "inferred_sign": sign,
                "mae_radps": round(mae, 4),
                "mae_degps": round(math.degrees(mae), 2),
            }
        )

    res_arr = np.asarray(world_vr_residuals, dtype=np.float64) if world_vr_residuals else np.empty(0)
    res_stats = (
        {
            "count": int(res_arr.size),
            "mean_mps": round(float(np.mean(res_arr)), 4),
            "std_mps": round(float(np.std(res_arr)), 4),
            "abs_p90_mps": round(float(np.percentile(np.abs(res_arr), 90)), 4),
            "abs_p95_mps": round(float(np.percentile(np.abs(res_arr), 95)), 4),
        }
        if res_arr.size > 0
        else {"count": 0}
    )

    return {
        "frames_with_can_evaluated": frames_with_can,
        "ransac_vs_can_all_err_mps": _percentiles(can_speed_errs),
        "ransac_vs_can_moving_err_mps": _percentiles(can_moving_errs),
        "phone_imu_vs_can_yaw": gyro_summary,
        "static_world_vr_residual": res_stats,
    }


# ---------------------------------------------------------------------------
# 7. Onboard TLV 3 Tracker Failure-Mode Audit
# ---------------------------------------------------------------------------
def audit_onboard_tlv3_failures(sessions: Sequence[AlignedSession]) -> Dict[str, Any]:
    """Audits onboard TLV 3 baseline weaknesses: standstill dropout, recall vs Vision, FP rate, churn."""
    frames_with_tlv3 = 0
    standstill_frames = 0
    standstill_confirmed_tracks_sum = 0
    standstill_stationary_tracks_sum = 0
    moving_frames = 0
    moving_confirmed_tracks_sum = 0
    moving_stationary_tracks_sum = 0

    track_lifespans: List[int] = []

    # Vision-backed recall & FP audit
    vis_obj_by_bin: Dict[str, int] = defaultdict(int)
    vis_matched_by_bin: Dict[str, int] = defaultdict(int)
    tlv3_in_fov_total = 0
    tlv3_in_fov_unmatched = 0

    for sess in sessions:
        if sess.source_kind != "raw_bin":
            continue
        tid_counts: Dict[int, int] = defaultdict(int)

        for rf, v_idx in zip(sess.radar_frames, sess.radar_to_vision_idx):
            trks = rf.tracks
            frames_with_tlv3 += 1
            is_ss, _ = _is_standstill_frame(rf)

            conf_mask = (trks["state"] == 3) | (trks["state"] == 4) if len(trks) > 0 else np.empty(0, dtype=bool)
            n_conf = int(np.sum(conf_mask)) if len(trks) > 0 else 0
            n_stat = int(np.sum(conf_mask & (trks["is_stationary"] != 0))) if len(trks) > 0 else 0

            if is_ss:
                standstill_frames += 1
                standstill_confirmed_tracks_sum += n_conf
                standstill_stationary_tracks_sum += n_stat
            else:
                moving_frames += 1
                moving_confirmed_tracks_sum += n_conf
                moving_stationary_tracks_sum += n_stat

            if len(trks) > 0:
                for tid in trks["tid"][conf_mask].tolist():
                    tid_counts[int(tid)] += 1

            # Compare confirmed TLV 3 tracks against Vision tracks when synced
            if v_idx >= 0 and sess.has_vision:
                vf = sess.vision_frames[v_idx]
                valid_v = [vt for vt in vf.tracks if vt.confidence >= 0.35 and 3.0 <= vt.range_m <= 70.0]
                tx = trks["x"][conf_mask].astype(np.float64) if n_conf > 0 else np.empty(0)
                ty = trks["y"][conf_mask].astype(np.float64) if n_conf > 0 else np.empty(0)
                t_matched = np.zeros(n_conf, dtype=bool)

                for vt in valid_v:
                    b = "0-20m" if vt.range_m < 20.0 else ("20-40m" if vt.range_m < 40.0 else "40-70m")
                    vis_obj_by_bin[b] += 1
                    if n_conf > 0:
                        d_lat = np.abs(tx - vt.x_radar_m)
                        d_lon = np.abs(ty - vt.y_radar_m)
                        max_dlon = max(4.5, 0.20 * vt.range_m + 0.004 * vt.range_m * vt.range_m)
                        max_dlat = max(2.5, 0.14 * vt.range_m)
                        hits = (d_lon <= max_dlon) & (d_lat <= max_dlat)
                        if np.any(hits):
                            vis_matched_by_bin[b] += 1
                            best_k = int(np.argmin(np.where(hits, d_lon + d_lat, np.inf)))
                            t_matched[best_k] = True

                if n_conf > 0:
                    in_fov = compute_reliable_camera_fov_mask(tx, ty, sess.calib, min_y_m=4.0, max_y_m=50.0)
                    tlv3_in_fov_total += int(np.sum(in_fov))
                    tlv3_in_fov_unmatched += int(np.sum(in_fov & (~t_matched)))

        track_lifespans.extend(tid_counts.values())

    recall_by_bin = {}
    for b in ("0-20m", "20-40m", "40-70m"):
        tot = vis_obj_by_bin.get(b, 0)
        hit = vis_matched_by_bin.get(b, 0)
        recall_by_bin[b] = {
            "vision_objects": tot,
            "matched_tlv3": hit,
            "recall_pct": round(100.0 * hit / max(tot, 1), 2) if tot > 0 else None,
        }

    ls_arr = np.asarray(track_lifespans, dtype=np.float64) if track_lifespans else np.empty(0)
    short_churn_pct = round(100.0 * float(np.mean(ls_arr < 10.0)), 2) if ls_arr.size > 0 else 0.0

    return {
        "frames_with_tlv3_audited": frames_with_tlv3,
        "standstill_frames": standstill_frames,
        "standstill_mean_confirmed_tracks": round(standstill_confirmed_tracks_sum / max(standstill_frames, 1), 3),
        "standstill_mean_stationary_tracks": round(standstill_stationary_tracks_sum / max(standstill_frames, 1), 3),
        "moving_frames": moving_frames,
        "moving_mean_confirmed_tracks": round(moving_confirmed_tracks_sum / max(moving_frames, 1), 3),
        "moving_mean_stationary_tracks": round(moving_stationary_tracks_sum / max(moving_frames, 1), 3),
        "unique_confirmed_tracks": int(ls_arr.size),
        "track_lifespan_frames": _percentiles(track_lifespans),
        "short_lived_churn_lt_10_frames_pct": short_churn_pct,
        "vision_recall_by_range": recall_by_bin,
        "tlv3_in_fov_tracks_evaluated": tlv3_in_fov_total,
        "tlv3_in_fov_unmatched_tracks": tlv3_in_fov_unmatched,
        "tlv3_in_fov_unmatched_pct": round(100.0 * tlv3_in_fov_unmatched / max(tlv3_in_fov_total, 1), 2)
        if tlv3_in_fov_total > 0
        else None,
    }
