"""
Generates 6 diagnostic PNG charts + Markdown & self-contained HTML Radar Behavior Reports
for Phase 1 AWR1843BOOST point-cloud characterization (Plan #131).
"""

from __future__ import annotations

import base64
import json
import os
from typing import Any, Dict, List, Optional, Sequence

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from .session_reader import AlignedSession
from .vision_radar_profiler import RANGE_BINS, VisionProfilerSummary

plt.rcParams.update(
    {
        "figure.facecolor": "#0f172a",
        "axes.facecolor": "#1e293b",
        "axes.edgecolor": "#475569",
        "axes.labelcolor": "#e2e8f0",
        "text.color": "#e2e8f0",
        "xtick.color": "#cbd5e1",
        "ytick.color": "#cbd5e1",
        "grid.color": "#334155",
        "grid.alpha": 0.6,
        "font.size": 10,
    }
)


def _save_fig(fig: plt.Figure, path: str) -> str:
    fig.tight_layout()
    fig.savefig(path, dpi=140, facecolor=fig.get_facecolor())
    plt.close(fig)
    return path


def _plot_z_trust(z_res: Dict[str, Any], out_dir: str) -> str:
    bins = [b for b in z_res["bins"] if b.get("count", 0) > 0]
    r_mid = [b["range_mid_m"] for b in bins]
    z_std = [b["z_std_m"] for b in bins]
    z_rsig = [b["z_robust_sigma_m"] for b in bins]
    z_p95 = [b["z_p95_abs_m"] for b in bins]
    frac25 = [100.0 * b["frac_abs_z_gt_2p5m"] for b in bins]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5))
    if r_mid:
        ax1.plot(r_mid, z_std, "o-", color="#38bdf8", label="Raw Z Std (m)")
        ax1.plot(r_mid, z_rsig, "s-", color="#22c55e", label="Robust Sigma (IQR/1.35)")
        ax1.plot(r_mid, z_p95, "^--", color="#f59e0b", label="P95 |Z| (m)")
        r_line = np.linspace(0, 80, 100)
        fit_line = z_res["fit_sigma_z0_m"] + z_res["fit_sigma_z_per_meter"] * r_line
        ax1.plot(r_line, fit_line, ":", color="#f43f5e", linewidth=2, label="Linear Fit sigma_z(R)")
        ax1.axvline(
            z_res["recommended_reliable_max_range_m"],
            color="#a855f7",
            linestyle="--",
            label=f"Z-Trust Cutoff ({z_res['recommended_reliable_max_range_m']:.1f}m)",
        )
    ax1.set_title("AWR1843 Z-Elevation Scatter vs. Range")
    ax1.set_xlabel("Range R (m)")
    ax1.set_ylabel("Vertical Spread (m)")
    ax1.grid(True)
    ax1.legend(facecolor="#0f172a", edgecolor="#475569", fontsize=8.5)

    # Panel 2: % |Z| > 2.5m + Vision same-object 3D DBSCAN shatter rate by range
    if r_mid:
        ax2.bar(r_mid, frac25, width=4.0, color="#fb7185", alpha=0.65, label="% Points with |Z| > 2.5m")
    vis_shat = z_res.get("vision_shatter_by_range", {})
    if vis_shat:
        mids = [7.5, 22.5, 40.0, 65.0]
        lbls = ["0-15m", "15-30m", "30-50m", "50-80m"]
        rates = [
            100.0 * vis_shat.get(l, {}).get("shattered_3d", 0) / max(vis_shat.get(l, {}).get("pairs_2d", 0), 1)
            for l in lbls
        ]
        ax2.plot(mids, rates, "D-", color="#facc15", linewidth=2.2, markersize=7, label="Vision Same-Obj 3D Shatter %")
    ax2.set_title(
        f"Far-Field Z Contamination & 3D DBSCAN Shatter (All: {z_res['general_3d_shatter_pct']:.1f}% | Vision: {z_res['vision_same_obj_shatter_pct']:.1f}%)"
    )
    ax2.set_xlabel("Range R (m)")
    ax2.set_ylabel("Percentage (%)")
    ax2.grid(True)
    ax2.legend(facecolor="#0f172a", edgecolor="#475569", fontsize=8.5)
    return _save_fig(fig, os.path.join(out_dir, "01_z_trust_and_3d_shatter.png"))


def _plot_standstill_jitter(jitter_res: Dict[str, Any], out_dir: str) -> str:
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5))

    dop = jitter_res.get("abs_doppler_distribution", {})
    labels = ["P50", "P90", "P95", "P99", "P99.5"]
    vals = [
        dop.get("p50_mps", 0.0),
        dop.get("p90_mps", 0.0),
        dop.get("p95_mps", 0.0),
        dop.get("p99_mps", 0.0),
        dop.get("p99p5_mps", 0.0),
    ]
    ax1.bar(labels, vals, color=["#22c55e", "#38bdf8", "#f59e0b", "#fb7185", "#ef4444"])
    ax1.axhline(0.05, color="#facc15", linestyle="--", linewidth=2, label="Onboard Stop Gate (0.05 m/s)")
    ax1.set_title(
        f"Standstill |Doppler| Percentiles ({jitter_res['pct_gt_onboard_0p05_mps']:.1f}% > 0.05 m/s)"
    )
    ax1.set_ylabel("Absolute Doppler (m/s)")
    ax1.grid(True, axis="y")
    ax1.legend(facecolor="#0f172a", edgecolor="#475569")

    metrics = [
        ("Range σ (m)", jitter_res.get("cell_sigma_r_m", {}).get("p50", 0.0), jitter_res.get("cell_sigma_r_m", {}).get("p90", 0.0)),
        ("XY Wobble (m)", jitter_res.get("cell_sigma_xy_m", {}).get("p50", 0.0), jitter_res.get("cell_sigma_xy_m", {}).get("p90", 0.0)),
        ("Az σ (deg)", jitter_res.get("cell_sigma_az_deg", {}).get("p50", 0.0), jitter_res.get("cell_sigma_az_deg", {}).get("p90", 0.0)),
        ("Doppler σ (m/s)", jitter_res.get("cell_sigma_vr_mps", {}).get("p50", 0.0), jitter_res.get("cell_sigma_vr_mps", {}).get("p90", 0.0)),
        ("SNR σ (dB)", jitter_res.get("cell_sigma_snr_db", {}).get("p50", 0.0), jitter_res.get("cell_sigma_snr_db", {}).get("p90", 0.0)),
    ]
    x = np.arange(len(metrics))
    w = 0.35
    ax2.bar(x - w / 2, [m[1] for m in metrics], w, color="#38bdf8", label="Cell Median (P50)")
    ax2.bar(x + w / 2, [m[2] for m in metrics], w, color="#a855f7", label="Cell P90")
    ax2.set_xticks(x)
    ax2.set_xticklabels([m[0] for m in metrics], rotation=18)
    ax2.set_title(f"Persistent Static Cell Jitter (n={jitter_res['tracked_static_cells_count']} cells)")
    ax2.grid(True, axis="y")
    ax2.legend(facecolor="#0f172a", edgecolor="#475569")
    return _save_fig(fig, os.path.join(out_dir, "02_standstill_jitter_profile.png"))


def _plot_antenna_and_rcs(rcs_res: Dict[str, Any], out_dir: str) -> str:
    az = np.asarray(rcs_res["azimuth_grid_deg"], dtype=np.float64)
    emp = [np.nan if v is None else float(v) for v in rcs_res["empirical_rel_gain_db"]]
    lut = np.asarray(rcs_res["two_way_gain_lut_db"], dtype=np.float64)
    counts = np.asarray(rcs_res["bin_counts"], dtype=np.float64)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5))
    ax1.plot(az, emp, "o", color="#38bdf8", label="Empirical Median Rel Gain (dB)")
    ax1.plot(az, lut, "-", color="#f59e0b", linewidth=2.2, label=f"Calibrated LUT (k_az={rcs_res['fit_k_az_db_per_rad2']:.1f})")
    ax1.set_title("Empirical Two-Way Azimuth Antenna Roll-Off 2*G(theta)")
    ax1.set_xlabel("Azimuth Angle (deg)")
    ax1.set_ylabel("Relative Gain vs. Boresight (dB)")
    ax1.grid(True)
    ax1.legend(facecolor="#0f172a", edgecolor="#475569")

    ax2.bar(az, counts, width=4.2, color="#22c55e", alpha=0.8)
    ax2.set_title(
        f"Azimuth Detection Density (SNR-log10R slope: {rcs_res['boresight_snr_vs_log10r_slope_db_per_dec']:.1f} dB/dec)"
    )
    ax2.set_xlabel("Azimuth Angle (deg)")
    ax2.set_ylabel("Sampled Point Count")
    ax2.grid(True, axis="y")
    return _save_fig(fig, os.path.join(out_dir, "03_antenna_rolloff_and_rcs.png"))


def _plot_vision_class_matrix(vision_summary: Optional[VisionProfilerSummary], out_dir: str) -> str:
    fig, axes = plt.subplots(1, 3, figsize=(15, 5))
    classes = ["truck_bus", "car", "two_wheeler", "person"]
    r_labels = [lbl for lbl, _, _ in RANGE_BINS]

    if vision_summary is None or not vision_summary.class_x_range_matrix:
        for ax in axes:
            ax.text(0.5, 0.5, "No Vision-matched sessions", ha="center", va="center")
        return _save_fig(fig, os.path.join(out_dir, "04_vision_class_x_range_matrix.png"))

    mat = vision_summary.class_x_range_matrix
    specs = [
        ("Median Point Count (N_pts)", "num_points", "p50", "viridis"),
        ("Median Raw RCS (dB rel)", "rcs_raw_mean", "p50", "plasma"),
        ("Median Spatial Extent XY (m)", "extent_xy_m", "p50", "cividis"),
    ]
    for ax, (title, metric_key, stat_key, cmap) in zip(axes, specs):
        grid = np.full((len(classes), len(r_labels)), np.nan)
        for ci, c in enumerate(classes):
            for ri, rl in enumerate(r_labels):
                cell = mat.get(c, {}).get(rl, {})
                if cell.get("instance_count", 0) >= 3:
                    grid[ci, ri] = cell.get(metric_key, {}).get(stat_key, np.nan)
        im = ax.imshow(grid, cmap=cmap, aspect="auto")
        ax.set_xticks(range(len(r_labels)))
        ax.set_xticklabels(r_labels)
        ax.set_yticks(range(len(classes)))
        ax.set_yticklabels(classes)
        ax.set_title(title)
        for ci in range(len(classes)):
            for ri in range(len(r_labels)):
                v = grid[ci, ri]
                txt = f"{v:.1f}" if np.isfinite(v) else "—"
                ax.text(ri, ci, txt, ha="center", va="center", color="white", fontweight="bold", fontsize=9)
        fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)

    fig.suptitle("Test 0 Vision-Guided Radar Signature Matrix: Large Far vs. Small Near", fontsize=12)
    return _save_fig(fig, os.path.join(out_dir, "04_vision_class_x_range_matrix.png"))


def _plot_multipath(mp_res: Dict[str, Any], out_dir: str) -> str:
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5))

    cats = ["Az Sidelobe", "Double-Bounce", "Trailing Wake"]
    p50s = [
        mp_res["sidelobe_candidate_dsnr_db"]["p50"],
        mp_res["double_bounce_candidate_dsnr_db"]["p50"],
        mp_res["trailing_wake_candidate_dsnr_db"]["p50"],
    ]
    p75s = [
        mp_res["sidelobe_candidate_dsnr_db"]["p75"],
        mp_res["double_bounce_candidate_dsnr_db"]["p75"],
        mp_res["trailing_wake_candidate_dsnr_db"]["p75"],
    ]
    x = np.arange(len(cats))
    ax1.bar(x - 0.18, p50s, 0.35, color="#38bdf8", label="ΔSNR P50 (dB)")
    ax1.bar(x + 0.18, p75s, 0.35, color="#f59e0b", label="ΔSNR P75 (dB)")
    ax1.set_xticks(x)
    ax1.set_xticklabels(cats)
    ax1.set_ylabel("Primary - Ghost ΔSNR (dB)")
    ax1.set_title("Empirical Multipath Candidate ΔSNR Separation")
    ax1.grid(True, axis="y")
    ax1.legend(facecolor="#0f172a", edgecolor="#475569")

    counts = [
        mp_res["sidelobe_candidate_dsnr_db"]["count"],
        mp_res["double_bounce_candidate_dsnr_db"]["count"],
        mp_res["trailing_wake_candidate_dsnr_db"]["count"],
        mp_res["onboard_row_filter_false_deletions"],
    ]
    ax2.bar(
        ["Sidelobe\nPairs", "2x Bounce\nPairs", "Wake\nPairs", "Onboard Row-Filter\nFalse Real Deletions"],
        counts,
        color=["#38bdf8", "#a855f7", "#22c55e", "#ef4444"],
    )
    ax2.set_title(
        f"Multipath Candidates vs. Onboard 2m-Row False Deletions ({mp_res['onboard_row_filter_false_deletion_pct']:.1f}%)"
    )
    ax2.set_ylabel("Event Count")
    ax2.grid(True, axis="y")
    return _save_fig(fig, os.path.join(out_dir, "05_multipath_and_row_collision.png"))


def _plot_ego_and_tlv3(ego_res: Dict[str, Any], tlv3_res: Dict[str, Any], out_dir: str) -> str:
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5))

    # Panel 1: Onboard TLV 3 recall by range & FP rate
    rec = tlv3_res.get("vision_recall_by_range", {})
    r_bins = ["0-20m", "20-40m", "40-70m"]
    r_vals = [rec.get(b, {}).get("recall_pct") or 0.0 for b in r_bins]
    ax1.bar(r_bins, r_vals, color=["#22c55e", "#f59e0b", "#ef4444"])
    ax1.set_ylim(0, 105)
    ax1.set_ylabel("Onboard TLV 3 Recall vs. Vision (%)")
    fp_pct = tlv3_res.get("tlv3_in_fov_unmatched_pct")
    fp_txt = f"{fp_pct:.1f}%" if fp_pct is not None else "N/A"
    ax1.set_title(f"Onboard TLV 3 Recall by Range (In-FOV Unmatched FP: {fp_txt})")
    ax1.grid(True, axis="y")

    # Panel 2: Standstill vs. Moving Stationary Track Count + RANSAC MAE
    labels = [
        "TLV3 Stat/Fr\n(Standstill)",
        "TLV3 Stat/Fr\n(Moving)",
        "RANSAC Moving\nP50 Err (m/s)",
        "RANSAC Moving\nP90 Err (m/s)",
    ]
    vals = [
        tlv3_res.get("standstill_mean_stationary_tracks", 0.0),
        tlv3_res.get("moving_mean_stationary_tracks", 0.0),
        ego_res.get("ransac_vs_can_moving_err_mps", {}).get("p50", 0.0),
        ego_res.get("ransac_vs_can_moving_err_mps", {}).get("p90", 0.0),
    ]
    ax2.bar(labels, vals, color=["#ef4444", "#38bdf8", "#22c55e", "#f59e0b"])
    ax2.set_title(f"TLV3 Standstill Dropout & Pure-Radar RANSAC Error (Short Churn <10f: {tlv3_res['short_lived_churn_lt_10_frames_pct']:.1f}%)")
    ax2.grid(True, axis="y")
    return _save_fig(fig, os.path.join(out_dir, "06_ego_residuals_and_tlv3_audit.png"))


def generate_characterization_reports(
    out_dir: str,
    sessions: Sequence[AlignedSession],
    z_res: Dict[str, Any],
    jitter_res: Dict[str, Any],
    rcs_res: Dict[str, Any],
    clutter_res: Dict[str, Any],
    multipath_res: Dict[str, Any],
    ego_res: Dict[str, Any],
    tlv3_res: Dict[str, Any],
    profile: Dict[str, Any],
    vision_summary: Optional[VisionProfilerSummary] = None,
) -> Dict[str, str]:
    """Writes all 6 PNG charts, `radar_sensor_profile.json`, `.md` report, and self-contained `.html`."""
    os.makedirs(out_dir, exist_ok=True)

    charts = [
        _plot_z_trust(z_res, out_dir),
        _plot_standstill_jitter(jitter_res, out_dir),
        _plot_antenna_and_rcs(rcs_res, out_dir),
        _plot_vision_class_matrix(vision_summary, out_dir),
        _plot_multipath(multipath_res, out_dir),
        _plot_ego_and_tlv3(ego_res, tlv3_res, out_dir),
    ]

    profile_path = os.path.join(out_dir, "radar_sensor_profile.json")
    with open(profile_path, "w", encoding="utf-8") as f:
        json.dump(profile, f, indent=2)

    raw_stats_path = os.path.join(out_dir, "characterization_raw_metrics.json")
    with open(raw_stats_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "z_trust": z_res,
                "standstill_jitter": jitter_res,
                "rcs_antenna": rcs_res,
                "clutter_zoo": clutter_res,
                "multipath": multipath_res,
                "ego_motion": ego_res,
                "tlv3_audit": tlv3_res,
                "vision_class_x_range": vision_summary.class_x_range_matrix if vision_summary else {},
            },
            f,
            indent=2,
        )

    # Markdown report
    lines: List[str] = [
        "# TI AWR1843BOOST Empirical Radar Point-Cloud Characterization Report",
        "",
        f"- **Generated (UTC):** `{profile['generated_utc']}`",
        f"- **Firmware (TLV 7):** DSS `{profile['firmware_binding']['dss_version']}`, MSS `{profile['firmware_binding']['mss_version']}`, Tracker `{profile['firmware_binding']['tracking_version']}` (Q={profile['firmware_binding']['dominant_xyz_q_format']}, step={profile['firmware_binding']['quantization_step_m']} m)",
        f"- **Sessions Analyzed:** `{len(sessions)}` (`{profile['provenance']['total_radar_frames']:,}` radar frames total; `{len(profile['provenance']['vision_matched_sessions'])}` Vision-matched sessions)",
        "",
        "## 1. Key Empirical Findings & Confirmed DSP Quirks",
        "",
        f"1. **Far-Field Z-Axis Scatter:** Empirical $\\sigma_z(R) \\approx {z_res['fit_sigma_z0_m']:.2f} + {z_res['fit_sigma_z_per_meter']:.4f} R$ m. Reliable Z-trust cutoff: **`{z_res['recommended_reliable_max_range_m']:.1f} m`**. Onboard 3D `myDBSCAN` (`dx²+dy²+dz² <= 9`) shatters **`{z_res['general_3d_shatter_pct']:.1f}%`** of 2D-close point pairs (`{z_res['vision_same_obj_shatter_pct']:.1f}%` on Vision-confirmed same-object pairs).",
        f"2. **Standstill Jitter vs. Onboard 0.05 m/s Gate:** Across `{jitter_res['standstill_segments']}` standstill segments (`{jitter_res['standstill_frames_total']:,}` frames), **`{jitter_res['pct_gt_onboard_0p05_mps']:.1f}%`** of static points exceed onboard's `0.05 m/s` gate! Empirical standstill P95=`{jitter_res['abs_doppler_distribution']['p95_mps']:.3f}` m/s, P99.5=`{jitter_res['abs_doppler_distribution']['p99p5_mps']:.3f}` m/s. Recommended static Doppler floor: **`{profile['polar_noise_model']['static_doppler_99p5_mps']:.3f} m/s`**.",
        f"3. **Antenna Gain Roll-Off & RCS Scaling:** Fitted azimuth roll-off $k_{{az}} = {rcs_res['fit_k_az_db_per_rad2']:.2f}$ dB/rad², boresight SNR slope = `{rcs_res['boresight_snr_vs_log10r_slope_db_per_dec']:.1f}` dB/decade (vs. -40 dB/dec theoretical).",
        f"4. **Multipath & Destructive Row Filter:** Onboard `detectAndFilterReflections.py` (2 m Y-row + `|dv| < 0.5`) falsely collides **`{multipath_res['onboard_row_filter_false_deletions']}`** distinct Vision-confirmed real-object pairs (`{multipath_res['onboard_row_filter_false_deletion_pct']:.1f}%` of same-row pairs). Calibrated sidelobe gate requires `ΔSNR >= {profile['multipath_gates']['sidelobe_min_dsnr_db']:.1f} dB`.",
        f"5. **Ego-Motion Tiering:** Pure-Radar Doppler RANSAC vs. VCU CAN moving error P50=`{ego_res['ransac_vs_can_moving_err_mps']['p50']:.3f}` m/s, P90=`{ego_res['ransac_vs_can_moving_err_mps']['p90']:.3f}` m/s. Phone IMU vs. CAN yaw correlation = `{ego_res['phone_imu_vs_can_yaw'].get('pearson_corr', 'N/A')}` (MAE=`{ego_res['phone_imu_vs_can_yaw'].get('mae_degps', 'N/A')}` deg/s).",
        f"6. **Onboard TLV 3 Baseline Audit:** Standstill mean stationary tracks/frame = **`{tlv3_res['standstill_mean_stationary_tracks']:.3f}`** (vs. `{tlv3_res['moving_mean_stationary_tracks']:.3f}` moving); track churn (`< 10` frames) = **`{tlv3_res['short_lived_churn_lt_10_frames_pct']:.1f}%`**; Vision Recall: `0-20m={tlv3_res['vision_recall_by_range']['0-20m']['recall_pct']}%`, `20-40m={tlv3_res['vision_recall_by_range']['20-40m']['recall_pct']}%`, `40-70m={tlv3_res['vision_recall_by_range']['40-70m']['recall_pct']}%`; In-FOV Unmatched FP = **`{tlv3_res['tlv3_in_fov_unmatched_pct']}%`**.",
        "",
        "## 2. Test 0 Vision-Guided Class × Range Matrix (Large Far vs. Small Near)",
        "",
        "| Class | Range Bin | Instances | Pts (P50) | Raw RCS P50 (dB) | SNR P50 (dB) | Extent XY P50 (m) | Z Std P50 (m) |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    if vision_summary and vision_summary.class_x_range_matrix:
        for cls_g in ("truck_bus", "car", "two_wheeler", "person"):
            for rlbl, _, _ in RANGE_BINS:
                c = vision_summary.class_x_range_matrix.get(cls_g, {}).get(rlbl, {})
                n_i = c.get("instance_count", 0)
                if n_i == 0:
                    continue
                lines.append(
                    f"| `{cls_g}` | `{rlbl}` | {n_i} | {c['num_points']['p50']:.1f} | {c['rcs_raw_mean']['p50']:.1f} | {c['snr_mean']['p50']:.1f} | {c['extent_xy_m']['p50']:.2f} | {c['z_std']['p50']:.2f} |"
                )

    lines.extend(["", "## 3. Diagnostic Visualizations", ""])
    for ch in charts:
        bn = os.path.basename(ch)
        lines.append(f"![{bn}]({bn})")

    md_path = os.path.join(out_dir, "radar_behavior_report.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    # Self-contained HTML report with base64-embedded PNGs
    img_blocks = []
    for ch in charts:
        with open(ch, "rb") as imgf:
            b64 = base64.b64encode(imgf.read()).decode("ascii")
        img_blocks.append(
            f"<div class='card'><h3>{os.path.basename(ch)}</h3><img src='data:image/png;base64,{b64}'/></div>"
        )
    html = f"""<!doctype html>
<html><head><meta charset='utf-8'><title>AWR1843 Radar Characterization Report</title>
<style>
body {{ font-family: Segoe UI, sans-serif; background: #0f172a; color: #e2e8f0; margin: 24px; }}
h1, h2, h3 {{ color: #38bdf8; }}
.card {{ background: #1e293b; border: 1px solid #334155; border-radius: 10px; padding: 16px; margin-bottom: 20px; }}
img {{ max-width: 100%; border-radius: 6px; }}
pre {{ background: #0b1120; padding: 12px; border-radius: 8px; overflow-x: auto; font-size: 12px; }}
</style></head><body>
<h1>TI AWR1843BOOST Point-Cloud Characterization Report</h1>
<div class='card'><h2>Calibrated radar_sensor_profile.json</h2><pre>{json.dumps(profile, indent=2)}</pre></div>
{''.join(img_blocks)}
</body></html>"""
    html_path = os.path.join(out_dir, "radar_behavior_report.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)

    return {
        "profile_json": profile_path,
        "raw_metrics_json": raw_stats_path,
        "report_md": md_path,
        "report_html": html_path,
    }
