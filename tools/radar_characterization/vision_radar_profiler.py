"""
Test 0: Automated Vision-Guided Radar Point-Cloud Profiler (Plan #131, Phase 1).

Projects raw TLV 1 radar points into synchronized Vision `bbox_2d` frustums using exact
`SpatialProjectionEngine.kt` math (with dual ground + mid-body anchors so AWR1843 Z-noise
never breaks projection), applies a quadratic range consistency gate, and produces:
  1. Stratified Object Class x Range Bin radar signature matrices ("large far vs. small near").
  2. Empirical comparison of Vision-matched objects vs. in-FOV unmatched clutter points.
  3. Onboard 3D `myDBSCAN` Z-shattering audit on same-object point pairs.
  4. Onboard `detectAndFilterReflections.py` same-2m-Y-row real-object collision audit.
  5. Optional compact auto-labeled point table (.npz) for sanity inspection.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .projection import CameraCalib, compute_reliable_camera_fov_mask, project_radar_points_to_image
from .session_reader import AlignedSession, VisionTrackRecord

RANGE_BINS: List[Tuple[str, float, float]] = [
    ("0-15m", 0.0, 15.0),
    ("15-30m", 15.0, 30.0),
    ("30-50m", 30.0, 50.0),
    ("50-80m", 50.0, 80.0),
]

CLASS_GROUPS = ("truck_bus", "car", "two_wheeler", "person", "in_fov_unmatched")
CLASS_TO_ID = {
    "out_of_cam_fov": -1,
    "in_fov_unmatched": 0,
    "car": 1,
    "truck_bus": 2,
    "two_wheeler": 3,
    "person": 4,
}


def normalize_vision_class(raw_name: str) -> str:
    n = raw_name.strip().lower()
    if n in ("truck", "bus", "train", "van", "heavy_vehicle"):
        return "truck_bus"
    if n in ("car", "sedan", "suv", "auto", "auto_rickshaw"):
        return "car"
    if n in ("motorcycle", "bicycle", "motorbike", "scooter", "rider", "two_wheeler"):
        return "two_wheeler"
    if n in ("person", "pedestrian"):
        return "person"
    return "car"


def range_bin_label(r_m: float) -> Optional[str]:
    for label, lo, hi in RANGE_BINS:
        if lo <= r_m < hi:
            return label
    return None


@dataclass
class ObjectInstanceRadarStats:
    """Radar point-cloud statistics for a single Vision object on a single frame."""

    session_id: str
    frame_number: int
    vision_track_id: int
    class_group: str
    vision_range_m: float
    radar_range_m: float
    azimuth_deg: float
    num_points: int
    snr_mean: float
    snr_std: float
    rcs_raw_mean: float
    rcs_raw_max: float
    z_mean: float
    z_std: float
    z_iqr: float
    extent_x_m: float
    extent_y_m: float
    doppler_mean: float
    doppler_std: float
    is_moving_vision: bool


@dataclass
class VisionProfilerSummary:
    """Aggregated Test 0 Vision-guided radar profiling results across sessions."""

    sessions_with_vision: List[str] = field(default_factory=list)
    total_synced_frames: int = 0
    total_points_evaluated: int = 0
    matched_points_by_class: Dict[str, int] = field(default_factory=dict)
    out_of_fov_points: int = 0
    in_fov_unmatched_points: int = 0
    instances: List[ObjectInstanceRadarStats] = field(default_factory=list)
    # Per-point feature pools (capped for memory efficiency) for clutter vs. vehicle comparison
    point_features_by_class: Dict[str, Dict[str, List[float]]] = field(default_factory=dict)
    # 3D myDBSCAN Z-shattering audit on same-object point pairs
    same_obj_2d_pairs: int = 0
    same_obj_3d_shattered_pairs: int = 0
    same_obj_shatter_by_range: Dict[str, Dict[str, int]] = field(default_factory=dict)
    # Onboard same-2m-Y-row reflection filter collision audit on distinct Vision-confirmed objects
    row_filter_pairs_checked: int = 0
    row_filter_false_deletions: int = 0
    # Stratified Class x Range Bin summary matrix
    class_x_range_matrix: Dict[str, Dict[str, Dict[str, Any]]] = field(default_factory=dict)


def _percentiles(vals: Sequence[float]) -> Dict[str, float]:
    if not vals:
        return {"count": 0, "p10": 0.0, "p25": 0.0, "p50": 0.0, "p75": 0.0, "p90": 0.0, "mean": 0.0}
    arr = np.asarray(vals, dtype=np.float64)
    q = np.percentile(arr, [10, 25, 50, 75, 90])
    return {
        "count": int(arr.size),
        "p10": round(float(q[0]), 3),
        "p25": round(float(q[1]), 3),
        "p50": round(float(q[2]), 3),
        "p75": round(float(q[3]), 3),
        "p90": round(float(q[4]), 3),
        "mean": round(float(np.mean(arr)), 3),
    }


def _match_points_to_vision_frame(
    pts: np.ndarray,
    v_tracks: Sequence[VisionTrackRecord],
    calib: CameraCalib,
    box_pad_x_frac: float = 0.14,
    box_pad_x_min_px: float = 14.0,
    box_pad_y_px: float = 12.0,
    min_vision_conf: float = 0.30,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Associates raw TLV 1 points in one frame to Vision tracks using Dual-Domain Gating:
      1. 2D Image Frustum Check: projects each radar point at 3 height anchors
         (ground = -radarHeightM, mid-bumper = 0.0 m, upper-body = +0.5 m) to stay immune
         to noisy raw AWR1843 z elevation.
      2. Quadratic Range Consistency Gate: absorbs monocular IPM depth uncertainty at range
         while preventing close objects from stealing distant background object points.

    Returns:
      matched_track_idx : int32 array (N,), index into v_tracks or -1 if unmatched
      in_cam_fov        : bool array (N,), True if inside reliable camera HFOV
      r_radar           : float64 array (N,), 2D range hypot(x, y)
    """
    n = len(pts)
    if n == 0:
        return np.empty(0, dtype=np.int32), np.empty(0, dtype=bool), np.empty(0, dtype=np.float64)

    xr = pts["x"].astype(np.float64)
    yr = pts["y"].astype(np.float64)
    r_radar = np.hypot(xr, yr)
    in_fov = compute_reliable_camera_fov_mask(xr, yr, calib)

    matched_idx = np.full(n, -1, dtype=np.int32)
    if not v_tracks:
        return matched_idx, in_fov, r_radar

    # Dual/Tri-anchor projection (ground, radar-plane, upper-body)
    u_g, v_g, _, ok_g = project_radar_points_to_image(xr, yr, -calib.radar_height_m, calib)
    u_m, v_m, _, ok_m = project_radar_points_to_image(xr, yr, 0.0, calib)
    u_u, v_u, _, ok_u = project_radar_points_to_image(xr, yr, 0.55, calib)

    best_score = np.full(n, np.inf, dtype=np.float64)

    for t_i, vt in enumerate(v_tracks):
        if vt.confidence < min_vision_conf:
            continue
        x1, y1, x2, y2 = vt.bbox_2d
        bw = max(x2 - x1, 1.0)
        pad_x = max(bw * box_pad_x_frac, box_pad_x_min_px)
        bx1 = x1 - pad_x
        bx2 = x2 + pad_x
        by1 = y1 - box_pad_y_px
        by2 = y2 + box_pad_y_px

        hit_g = ok_g & (u_g >= bx1) & (u_g <= bx2) & (v_g >= by1) & (v_g <= by2)
        hit_m = ok_m & (u_m >= bx1) & (u_m <= bx2) & (v_m >= by1) & (v_m <= by2)
        hit_u = ok_u & (u_u >= bx1) & (u_u <= bx2) & (v_u >= by1) & (v_u <= by2)
        in_box = hit_g | hit_m | hit_u
        if not np.any(in_box):
            continue

        # Quadratic range consistency gate (calibrated to monocular IPM depth uncertainty)
        v_rng = max(vt.range_m, 2.0)
        max_dr = max(3.5, 0.15 * v_rng + 0.0025 * (v_rng * v_rng))
        dr = np.abs(r_radar - v_rng)

        # Also check lateral proximity when close (< 25 m)
        d_lat = np.abs(xr - vt.x_radar_m)
        max_dlat = max(2.2, 0.14 * v_rng)

        ok = in_box & (dr <= max_dr) & ((v_rng > 25.0) | (d_lat <= max_dlat))
        if not np.any(ok):
            continue

        # Prefer closest range match + center-of-box proximity
        u_best = np.where(hit_m, u_m, np.where(hit_g, u_g, u_u))
        cx_box = 0.5 * (x1 + x2)
        u_norm_err = np.abs(u_best - cx_box) / max(bw, 10.0)
        score = (dr / max_dr) + 0.35 * u_norm_err

        better = ok & (score < best_score)
        matched_idx[better] = t_i
        best_score[better] = score[better]

    return matched_idx, in_fov, r_radar


def profile_vision_matched_sessions(
    sessions: Sequence[AlignedSession],
    max_point_samples_per_class: int = 80_000,
    export_npz_path: Optional[str] = None,
) -> VisionProfilerSummary:
    """
    Runs Test 0 Vision-guided radar profiling across all sessions that have aligned Vision tracks.
    """
    summary = VisionProfilerSummary()
    matched_counts: Dict[str, int] = defaultdict(int)
    feat_pools: Dict[str, Dict[str, List[float]]] = {
        c: {"range": [], "az_deg": [], "snr": [], "rcs_raw": [], "z": [], "doppler": []}
        for c in CLASS_GROUPS
    }
    shatter_by_rng: Dict[str, Dict[str, int]] = {
        lbl: {"pairs_2d": 0, "shattered_3d": 0} for lbl, _, _ in RANGE_BINS
    }

    npz_rows: List[np.ndarray] = []

    for sess in sessions:
        if not sess.has_vision:
            continue
        summary.sessions_with_vision.append(sess.session_id)

        for rf, v_idx in zip(sess.radar_frames, sess.radar_to_vision_idx):
            if v_idx < 0:
                continue
            pts = rf.points
            if len(pts) == 0:
                continue
            vf = sess.vision_frames[v_idx]
            summary.total_synced_frames += 1
            summary.total_points_evaluated += len(pts)

            matched_tidx, in_fov, r_radar = _match_points_to_vision_frame(pts, vf.tracks, sess.calib)

            xr = pts["x"].astype(np.float64)
            yr = pts["y"].astype(np.float64)
            zr = pts["z"].astype(np.float64)
            vr = pts["doppler"].astype(np.float64)
            snr = pts["snr_db"].astype(np.float64)
            az_deg = np.degrees(np.arctan2(xr, np.maximum(yr, 1e-3)))
            rcs_raw = snr + 40.0 * np.log10(np.maximum(r_radar, 1.0))

            unmatched_mask = matched_tidx < 0
            out_fov_mask = unmatched_mask & (~in_fov)
            in_fov_unmatched_mask = unmatched_mask & in_fov

            summary.out_of_fov_points += int(np.sum(out_fov_mask))
            n_clut = int(np.sum(in_fov_unmatched_mask))
            summary.in_fov_unmatched_points += n_clut
            matched_counts["in_fov_unmatched"] += n_clut

            # Sample in-FOV unmatched clutter features
            if n_clut > 0:
                pool = feat_pools["in_fov_unmatched"]
                rem = max_point_samples_per_class - len(pool["snr"])
                if rem > 0:
                    c_idx = np.flatnonzero(in_fov_unmatched_mask)[:rem]
                    pool["range"].extend(r_radar[c_idx].tolist())
                    pool["az_deg"].extend(az_deg[c_idx].tolist())
                    pool["snr"].extend(snr[c_idx].tolist())
                    pool["rcs_raw"].extend(rcs_raw[c_idx].tolist())
                    pool["z"].extend(zr[c_idx].tolist())
                    pool["doppler"].extend(vr[c_idx].tolist())

            # Per-object aggregation + 3D DBSCAN shattering + 2m Y-row collision check
            frame_obj_centroids: List[Tuple[float, float, float, int]] = []  # (y, vr, snr_mean, vtid)
            class_ids_frame = np.where(in_fov, 0, -1).astype(np.int16)
            vtid_frame = np.full(len(pts), -1, dtype=np.int32)

            unique_tidxs = np.unique(matched_tidx[matched_tidx >= 0])
            for t_i in unique_tidxs:
                vt = vf.tracks[int(t_i)]
                cls_grp = normalize_vision_class(vt.class_name)
                p_idx = np.flatnonzero(matched_tidx == t_i)
                n_p = int(p_idx.size)
                matched_counts[cls_grp] += n_p
                class_ids_frame[p_idx] = CLASS_TO_ID.get(cls_grp, 1)
                vtid_frame[p_idx] = vt.track_id

                pool = feat_pools[cls_grp]
                rem = max_point_samples_per_class - len(pool["snr"])
                if rem > 0:
                    take = p_idx[:rem]
                    pool["range"].extend(r_radar[take].tolist())
                    pool["az_deg"].extend(az_deg[take].tolist())
                    pool["snr"].extend(snr[take].tolist())
                    pool["rcs_raw"].extend(rcs_raw[take].tolist())
                    pool["z"].extend(zr[take].tolist())
                    pool["doppler"].extend(vr[take].tolist())

                px = xr[p_idx]
                py = yr[p_idx]
                pz = zr[p_idx]
                pv = vr[p_idx]
                ps = snr[p_idx]
                pr = r_radar[p_idx]
                prcs = rcs_raw[p_idx]
                paz = az_deg[p_idx]

                mean_r = float(np.mean(pr))
                z_q25, z_q75 = np.percentile(pz, [25, 75]) if n_p >= 2 else (float(pz[0]), float(pz[0]))
                inst = ObjectInstanceRadarStats(
                    session_id=sess.session_id,
                    frame_number=rf.frame_number,
                    vision_track_id=vt.track_id,
                    class_group=cls_grp,
                    vision_range_m=vt.range_m,
                    radar_range_m=mean_r,
                    azimuth_deg=float(np.mean(paz)),
                    num_points=n_p,
                    snr_mean=float(np.mean(ps)),
                    snr_std=float(np.std(ps)) if n_p > 1 else 0.0,
                    rcs_raw_mean=float(np.mean(prcs)),
                    rcs_raw_max=float(np.max(prcs)),
                    z_mean=float(np.mean(pz)),
                    z_std=float(np.std(pz)) if n_p > 1 else 0.0,
                    z_iqr=float(z_q75 - z_q25),
                    extent_x_m=float(np.max(px) - np.min(px)) if n_p > 1 else 0.0,
                    extent_y_m=float(np.max(py) - np.min(py)) if n_p > 1 else 0.0,
                    doppler_mean=float(np.mean(pv)),
                    doppler_std=float(np.std(pv)) if n_p > 1 else 0.0,
                    is_moving_vision=vt.is_moving,
                )
                summary.instances.append(inst)
                frame_obj_centroids.append((float(np.mean(py)), float(np.mean(pv)), float(np.mean(ps)), vt.track_id))

                # Onboard 3D myDBSCAN shattering check (epsilon_pos = 3.0 m, epsilon_vel = 1.0 m/s)
                if n_p >= 2:
                    dx = px[:, None] - px[None, :]
                    dy = py[:, None] - py[None, :]
                    dz = pz[:, None] - pz[None, :]
                    dv = np.abs(pv[:, None] - pv[None, :])
                    tri = np.triu_indices(n_p, k=1)
                    d2_sq = dx[tri] ** 2 + dy[tri] ** 2
                    d3_sq = d2_sq + dz[tri] ** 2
                    close_2d = (d2_sq <= 9.0) & (dv[tri] <= 1.0)
                    n_close_2d = int(np.sum(close_2d))
                    if n_close_2d > 0:
                        shattered = int(np.sum(close_2d & (d3_sq > 9.0)))
                        summary.same_obj_2d_pairs += n_close_2d
                        summary.same_obj_3d_shattered_pairs += shattered
                        rlbl = range_bin_label(mean_r)
                        if rlbl is not None:
                            shatter_by_rng[rlbl]["pairs_2d"] += n_close_2d
                            shatter_by_rng[rlbl]["shattered_3d"] += shattered

            # Onboard detectAndFilterReflections.py 2 m Y-row collision check on real Vision objects
            n_objs = len(frame_obj_centroids)
            if n_objs >= 2:
                for i in range(n_objs):
                    yi, vi, _, _ = frame_obj_centroids[i]
                    row_i = int(math.floor(yi / 2.0))
                    for j in range(i + 1, n_objs):
                        yj, vj, _, _ = frame_obj_centroids[j]
                        row_j = int(math.floor(yj / 2.0))
                        if row_i == row_j:
                            summary.row_filter_pairs_checked += 1
                            if abs(vi - vj) < 0.5:
                                summary.row_filter_false_deletions += 1

            if export_npz_path and len(npz_rows) < 4000:
                packed = np.column_stack(
                    [
                        xr,
                        yr,
                        zr,
                        vr,
                        snr,
                        rcs_raw,
                        class_ids_frame.astype(np.float64),
                        vtid_frame.astype(np.float64),
                        in_fov.astype(np.float64),
                    ]
                )
                npz_rows.append(packed.astype(np.float32))

    summary.matched_points_by_class = dict(matched_counts)
    summary.point_features_by_class = feat_pools
    summary.same_obj_shatter_by_range = shatter_by_rng

    # Build Stratified Class x Range Bin Signature Matrix ("Large Far vs. Small Near")
    matrix: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for cls_grp in ("truck_bus", "car", "two_wheeler", "person"):
        matrix[cls_grp] = {}
        for rlbl, lo, hi in RANGE_BINS:
            sub = [
                inst
                for inst in summary.instances
                if inst.class_group == cls_grp and lo <= inst.radar_range_m < hi
            ]
            matrix[cls_grp][rlbl] = {
                "instance_count": len(sub),
                "num_points": _percentiles([s.num_points for s in sub]),
                "rcs_raw_mean": _percentiles([s.rcs_raw_mean for s in sub]),
                "snr_mean": _percentiles([s.snr_mean for s in sub]),
                "snr_std": _percentiles([s.snr_std for s in sub if s.num_points >= 2]),
                "extent_xy_m": _percentiles([math.hypot(s.extent_x_m, s.extent_y_m) for s in sub if s.num_points >= 2]),
                "z_std": _percentiles([s.z_std for s in sub if s.num_points >= 2]),
                "doppler_std": _percentiles([s.doppler_std for s in sub if s.num_points >= 2]),
            }

    # Add point-level in-FOV unmatched clutter row across range bins
    matrix["in_fov_unmatched"] = {}
    c_rng = np.asarray(feat_pools["in_fov_unmatched"]["range"], dtype=np.float64)
    c_snr = np.asarray(feat_pools["in_fov_unmatched"]["snr"], dtype=np.float64)
    c_rcs = np.asarray(feat_pools["in_fov_unmatched"]["rcs_raw"], dtype=np.float64)
    c_z = np.asarray(feat_pools["in_fov_unmatched"]["z"], dtype=np.float64)
    for rlbl, lo, hi in RANGE_BINS:
        if c_rng.size > 0:
            m = (c_rng >= lo) & (c_rng < hi)
            matrix["in_fov_unmatched"][rlbl] = {
                "point_count": int(np.sum(m)),
                "snr_db": _percentiles(c_snr[m].tolist()),
                "rcs_raw_db": _percentiles(c_rcs[m].tolist()),
                "abs_z_m": _percentiles(np.abs(c_z[m]).tolist()),
            }
        else:
            matrix["in_fov_unmatched"][rlbl] = {"point_count": 0}

    summary.class_x_range_matrix = matrix

    if export_npz_path and npz_rows:
        stacked = np.vstack(npz_rows)
        np.savez_compressed(
            export_npz_path,
            points=stacked,
            columns=np.array(["x", "y", "z", "doppler", "snr_db", "rcs_raw_db", "class_id", "vision_track_id", "in_cam_fov"]),
        )

    return summary
